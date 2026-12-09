import { describe, expect, it } from "vitest";
import {
  buildRequestBody, buildWitnessBody, canAcceptReq, canCancelReq, canRejectReq, fromLocalInput, gridCellCls, gridCellText, isBlockingPoint, judgeCodeMap,
  kindStyle, noticeShort, panelButtons, pointText, requestError, toLocalInput, witnessError, type ReqDraft, type WitnessDraft,
} from "./logic";
import type { ReqAct } from "./qiApi";

const act = { act_seq: 7, sort_no: 50, act_name: "용접부 육안", wo_seq: 11 } as ReqAct;
const draft = (o: Partial<ReqDraft> = {}): ReqDraft => ({ woSeq: 11, act, targetKind: "작업지시", joints: [], wantAt: "2026-12-10T09:00", note: "", files: [], ...o });

describe("포인트 구분", () => {
  it("H는 붉고 모르는 값은 회색", () => {
    expect(kindStyle("H").cls).toContain("red");
    expect(kindStyle("W").text).toBe("W");
    expect(kindStyle(null).text).toBe("—");
    expect(kindStyle("X").cls).toContain("slate");
  });
  it("완료·면제가 아닌 H만 막는다", () => {
    expect(isBlockingPoint("H", "미도래")).toBe(true);
    expect(isBlockingPoint("H", "완료")).toBe(false);
    expect(isBlockingPoint("H", "면제")).toBe(false);
    expect(isBlockingPoint("W", "요청")).toBe(false);
  });
  it("포인트 글", () => {
    expect(pointText({ insp_party_name: "자체", point_kind_name: "H", status_name: "완료", insp_no: "QI-1", req_no: null })).toBe("자체 H 완료 QI-1");
    expect(pointText({ insp_party_name: "공인검사원", point_kind_name: "R", status_name: null, insp_no: null })).toBe("공인검사원 R 미도래");
  });
});

describe("버튼", () => {
  const b = {
    std_doc: { enabled: true, reason: null }, request: { enabled: false, reason: "ITP 미확정" },
    witness: { visible: true, enabled: true, reason: null }, self_input: { enabled: true }, round_input: { enabled: true },
  };
  it("기능이 없으면 숨긴다", () => {
    const v = panelButtons(b, ["QI.REQ"]);
    expect(v.request.show).toBe(true);
    expect(v.request.enabled).toBe(false);
    expect(v.request.reason).toBe("ITP 미확정");
    expect(v.witness.show).toBe(false);
    expect(v.self_input.show).toBe(false);
    expect(v.std_doc.show).toBe(true);
  });
  it("입회 기록은 서버 visible과 기능이 둘 다 있어야 보인다", () => {
    expect(panelButtons(b, ["QI.WITNESS.PROXY"]).witness.show).toBe(true);
    expect(panelButtons({ ...b, witness: { visible: false, enabled: false, reason: null } }, ["QI.WITNESS.PROXY"]).witness.show).toBe(false);
  });
});

describe("격자", () => {
  const empty = { insp_no: null, insp_date: null, inspector_name: null, status_name: null, judge_name: null, missing: false };
  it("빈 칸과 노랑", () => {
    expect(gridCellText(empty)).toBe("—");
    expect(gridCellCls({ ...empty, missing: true })).toContain("yellow");
    expect(gridCellCls(empty)).toContain("slate");
  });
  it("확정 합격", () => {
    const c = { ...empty, insp_no: "QI-9", insp_date: "2027-01-16", inspector_name: "박서준", status_name: "확정", judge_name: "합격" };
    expect(gridCellText(c)).toBe("✔ 01-16 박서준 QI-9");
    expect(gridCellCls(c)).toContain("emerald");
  });
});

describe("시각", () => {
  it("입력 값 변환", () => {
    expect(toLocalInput("2026-12-10T09:00:00")).toBe("2026-12-10T09:00");
    expect(fromLocalInput("2026-12-10T09:00")).toBe("2026-12-10T09:00:00");
    expect(fromLocalInput("2026-12-10T09:00:30")).toBe("2026-12-10T09:00:30");
  });
  it("통지 기한 부족", () => {
    expect(noticeShort("2026-12-10T09:00", "2026-12-09T09:00:00", 48)).toBe(true);
    expect(noticeShort("2026-12-12T09:00", "2026-12-09T09:00:00", 48)).toBe(false);
    expect(noticeShort("2026-12-10T09:00", "2026-12-09T09:00:00", 0)).toBe(false);
    expect(noticeShort("", "2026-12-09T09:00:00", 24)).toBe(false);
  });
});

describe("검사 요청", () => {
  it("입력 점검", () => {
    expect(requestError(draft())).toBe("");
    expect(requestError(draft({ act: null }))).toContain("활동");
    expect(requestError(draft({ targetKind: "이음" }))).toContain("이음");
    expect(requestError(draft({ wantAt: "" }))).toContain("희망");
    expect(requestError(draft({ woSeq: null }))).toContain("작업지시");
  });
  it("본문: 작업지시 전체", () => {
    expect(buildRequestBody(draft({ note: " 급함 ", callSeq: 3 }))).toEqual({
      wo_seq: 11, act_seq: 7, target_kind: "작업지시", want_at: "2026-12-10T09:00:00", note: "급함", call_seq: 3,
    });
  });
  it("본문: 이음은 joints를 싣고 다른 구분은 싣지 않는다", () => {
    const j = { joint_seq: 1, joint_no: "T-CW-001", repair_rev: 0, stage: null, stage_name: null };
    expect(buildRequestBody(draft({ targetKind: "이음", joints: [j] })).joints).toEqual([{ joint_seq: 1, joint_no: "T-CW-001", repair_rev: 0, stage: null }]);
    expect(buildRequestBody(draft({ targetKind: "품목", joints: [j] })).joints).toBeUndefined();
  });
  it("취소·접수·반려 조건", () => {
    const r = { status_name: "요청", requested_by: 5 };
    expect(canCancelReq(r, 5, [])).toBe(true);
    expect(canCancelReq(r, 6, [])).toBe(false);
    expect(canCancelReq(r, 6, ["QI.REQ.ACCEPT"])).toBe(true);
    expect(canCancelReq({ status_name: "접수", requested_by: 5 }, 5, [])).toBe(false);
    expect(canAcceptReq(r, ["QI.REQ"])).toBe(false);
    expect(canAcceptReq(r, ["QI.REQ.ACCEPT"])).toBe(true);
    expect(canRejectReq({ status_name: "통지중" }, ["QI.REQ.ACCEPT"])).toBe(true);
    expect(canRejectReq({ status_name: "완료" }, ["QI.REQ.ACCEPT"])).toBe(false);
  });
});

describe("입회 기록", () => {
  const file = { name: "a.jpg", data_b64: "AA==" };
  const wd = (o: Partial<WitnessDraft> = {}): WitnessDraft => ({
    linkInspSeq: 4, party: "공인검사원", witnessSeq: 2, freeName: "", freeOrg: "", way: "입회", at: "2026-12-10T10:00", judges: { 1: "합격" },
    opinion: "", condition: "", files: [file], ...o,
  });
  it("입력 점검", () => {
    expect(witnessError(wd(), [1], false, false)).toBe("");
    expect(witnessError(wd({ linkInspSeq: null }), [1], false, false)).toContain("자체");
    expect(witnessError(wd({ witnessSeq: null }), [1], false, false)).toContain("입회자");
    expect(witnessError(wd({ witnessSeq: null, freeName: "김" }), [1], false, false)).toBe("");
    expect(witnessError(wd({ judges: {} }), [1], false, false)).toContain("항목판정");
    expect(witnessError(wd({ files: [] }), [1], false, false)).toContain("서명본");
    expect(witnessError(wd(), [1], true, false)).toContain("확정된 뒤");
    expect(witnessError(wd(), [1], true, true)).toBe("");
  });
  it("본문: 명부 입회자와 [확정]", () => {
    const b = buildWitnessBody(wd({ opinion: "양호" }), [1], true);
    expect(b).toMatchObject({ link_insp_seq: 4, insp_party: "공인검사원", witness_seq: 2, witness_way: "입회", witness_at: "2026-12-10T10:00:00", opinion: "양호", confirm: true });
    expect(b.items).toEqual([{ insp_item_seq: 1, item_judge: "합격" }]);
    expect(b.witness_name).toBeUndefined();
  });
  it("본문: 명부 밖 입회자는 이름·소속, 확정이 아니면 confirm을 싣지 않는다", () => {
    const b = buildWitnessBody(wd({ witnessSeq: null, freeName: " 김입회 ", freeOrg: "발주처 A" }), [1], false);
    expect(b.witness_seq).toBeUndefined();
    expect(b.witness_name).toBe("김입회");
    expect(b.witness_org).toBe("발주처 A");
    expect(b.confirm).toBeUndefined();
  });
  it("판정 코드 표가 있으면 코드로 보낸다", () => {
    const codes = judgeCodeMap([{ insp_item_seq: 1, insp_item_cd: "VT", insp_item_name: "육안", result_value: null, item_judge: "6034001", item_judge_name: "합격" }]);
    expect(buildWitnessBody(wd({ judgeCodes: codes }), [1], false).items[0].item_judge).toBe("6034001");
  });
});
