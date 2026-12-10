import { describe, expect, it } from "vitest";
import type { NcrForm, NcTargetRow } from "./ncApi";
import { actButton, buildBody, ctxOf, ctxWithPicked, savedLines, EMPTY_STATE, existingText, initState, jointExtra, manualTarget, mergeState, missingFields, rowToTarget, targetLine, targetText, trimQty } from "./ncLogic";

const joint: NcTargetRow = {
  target_kind: "이음", target_no: "HPEV-CW-017", joint_seq: 17, piece_seq: null, tag_seq: null, prod_lot_seq: null, item_seq: 5, charge_seq: null,
  defect_rev: 0, qty: "1", jt_name: "원주 용접부", stamps: ["W-07"], wps_no: "WPS-01", wo_no: "202612160003",
};

const form = (over: Partial<NcrForm> = {}): NcrForm => ({
  ctx: { wo_seq: 1, targets: [] },
  wo: { wo_seq: 1, erp_wo_no: "202612160003", proc_cd: "P70", proc_name: "비파괴검사" },
  found_insp: { insp_seq: 9, insp_no: "QI-2027-00118" },
  defect_wo: { wo_seq: 1, erp_wo_no: "202612160003", proc_cd: "P50" },
  targets: [joint], target_text: "원주 용접부 HPEV-CW-017", defect_type_seq: 3, content: "QI-2027-00118 HPEV-CW-017 슬래그", found_via: "검사",
  existing: null, defect_types: [{ defect_type_seq: 3, defect_type_cd: "SLAG", defect_type_name: "슬래그" }], defect_causes: [],
  via_options: ["검사", "공정중"], disp_options: ["재작업", "보수"],
  buttons: { draft: { enabled: true, reason: null }, issue: { enabled: false, reason: "발행은 검사원·품질책임자(NC.ISSUE)만 합니다" } },
  error: null, ...over,
});

describe("initState·mergeState", () => {
  it("서버 값으로 미리 채운다", () => {
    expect(initState(form())).toEqual({ defect_type_seq: 3, defect_cause_cd: "", content: "QI-2027-00118 HPEV-CW-017 슬래그", found_via: "검사", proposed_disp: "" });
  });
  it("발견경로를 서버가 안 주면 선택지의 첫째", () => {
    expect(initState(form({ found_via: "" })).found_via).toBe("검사");
  });
  it("다시 받아도 사람이 넣은 값은 둔다", () => {
    const prev = { ...EMPTY_STATE, content: "손으로 쓴 글", defect_type_seq: 4, found_via: "공정중", proposed_disp: "보수" };
    expect(mergeState(prev, form())).toEqual({ defect_type_seq: 4, defect_cause_cd: "", content: "손으로 쓴 글", found_via: "공정중", proposed_disp: "보수" });
  });
  it("빈 칸만 서버 값으로 채운다", () => {
    const m = mergeState({ ...EMPTY_STATE }, form());
    expect(m.defect_type_seq).toBe(3);
    expect(m.content).toContain("슬래그");
  });
});

describe("missingFields", () => {
  it("발견경로·부적합 내용·불량유형(★)", () => {
    expect(missingFields(EMPTY_STATE)).toEqual(["발견경로", "부적합 내용", "불량유형"]);
    expect(missingFields({ ...EMPTY_STATE, found_via: "검사", content: "  ", defect_type_seq: 1 })).toEqual(["부적합 내용"]);
    expect(missingFields({ ...EMPTY_STATE, found_via: "검사", content: "x", defect_type_seq: 1 })).toEqual([]);
  });
});

describe("대상", () => {
  it("manualTarget: 번호가 비면 null, 이음은 차수, 그 밖은 수량", () => {
    expect(manualTarget("이음", " ", "", "")).toBeNull();
    expect(manualTarget("이음", "J-1", "1", "5")).toEqual({ target_kind: "이음", target_no: "J-1", defect_rev: 1 });
    expect(manualTarget("피스", "P-1", "1", "2")).toEqual({ target_kind: "피스", target_no: "P-1", qty: 2 });
    expect(manualTarget("피스", "P-1", "", "0")).toEqual({ target_kind: "피스", target_no: "P-1" });
  });
  it("rowToTarget: 번호표 키를 되돌려 보낸다", () => {
    expect(rowToTarget(joint)).toMatchObject({ target_kind: "이음", target_no: "HPEV-CW-017", joint_seq: 17, defect_rev: 0 });
    expect(rowToTarget(joint)).not.toHaveProperty("item_seq");
  });
  it("targetLine·jointExtra", () => {
    expect(targetLine(joint)).toBe("원주 용접부 HPEV-CW-017 R0");
    expect(targetLine({ ...joint, target_kind: "피스", target_no: "MI-01", defect_rev: null, qty: "2.0000" })).toBe("피스 MI-01 × 2");
    expect(jointExtra(joint)).toBe("용접사 W-07 · WPS WPS-01 · 작업지시 202612160003");
    expect(jointExtra({ ...joint, target_kind: "피스" })).toBe("");
  });
  it("targetText: 서버 글 우선, 없으면 행에서", () => {
    expect(targetText(form())).toBe("원주 용접부 HPEV-CW-017");
    expect(targetText(form({ target_text: null, targets: [joint, joint] }))).toBe("원주 용접부 HPEV-CW-017 R0 외 1");
    expect(targetText(null)).toBe("");
  });
  it("trimQty", () => { expect(trimQty("8.33000")).toBe("8.33"); expect(trimQty("1")).toBe("1"); expect(trimQty(3)).toBe("3"); });
});

describe("ctxOf", () => {
  it("채널은 POP, 대상은 바꾼 것", () => {
    const c = ctxOf({ channel: "관리화면", wo_seq: 5, result_seq: 2, found_insp_seq: 9, src: "QI" }, [{ target_kind: "이음", target_no: "J" }]);
    expect(c).toMatchObject({ channel: "POP", wo_seq: 5, result_seq: 2, found_insp_seq: 9, src: "QI", targets: [{ target_kind: "이음", target_no: "J" }] });
    expect(ctxOf(undefined, []).src).toBe("MANUAL");
  });
});

describe("actButton", () => {
  const ok = { ...EMPTY_STATE, found_via: "검사", content: "x", defect_type_seq: 3 };
  it("서버가 막은 발행은 서버 사유 그대로", () => {
    expect(actButton(form(), "발행", ok, false, false)).toEqual({ enabled: false, reason: "발행은 검사원·품질책임자(NC.ISSUE)만 합니다" });
  });
  it("초안은 필수 칸이 차야 한다", () => {
    expect(actButton(form(), "초안", { ...ok, content: "" }, false, false)).toEqual({ enabled: false, reason: "부적합 내용을(를) 넣으십시오." });
    expect(actButton(form(), "초안", ok, false, false).enabled).toBe(true);
  });
  it("처리 중·끝난 뒤·창 값 전에는 막는다", () => {
    expect(actButton(form(), "초안", ok, true, false).enabled).toBe(false);
    expect(actButton(form(), "초안", ok, false, true).enabled).toBe(false);
    expect(actButton(null, "초안", ok, false, false).enabled).toBe(false);
  });
  it("사유가 없으면 서버 오류 문구", () => {
    const f = form({ buttons: { draft: { enabled: false, reason: null }, issue: { enabled: false, reason: null } }, error: { code: "split_by_wo", message: "작업지시별로 나눠 발행하십시오." } });
    expect(actButton(f, "초안", ok, false, false).reason).toBe("작업지시별로 나눠 발행하십시오.");
  });
});

describe("buildBody", () => {
  it("비운 칸은 싣지 않는다", () => {
    const c = ctxOf({ wo_seq: 1 }, []);
    expect(buildBody(c, "초안", { ...EMPTY_STATE, found_via: "검사", content: " 글 ", defect_type_seq: 3 }, [])).toEqual({ ctx: c, act: "초안", content: "글", found_via: "검사", defect_type_seq: 3 });
  });
  it("원인·제안 처리유형·사진", () => {
    const b = buildBody(ctxOf({ wo_seq: 1 }, []), "발행", { ...EMPTY_STATE, found_via: "검사", content: "x", defect_type_seq: 3, defect_cause_cd: "C1", proposed_disp: "보수" }, [{ name: "a.jpg", data_b64: "QQ==" }]);
    expect(b).toMatchObject({ act: "발행", defect_cause_cd: "C1", proposed_disp: "보수", files: [{ name: "a.jpg", data_b64: "QQ==" }] });
  });
});

describe("existingText", () => {
  it("초안이면 이어서 발행 안내, 번호가 있으면 이미 있음", () => {
    expect(existingText(form())).toBe("");
    expect(existingText(form({ existing: { ncr_seq: 1, ncr_no: null, detail_step_name: "초안", content: "x" } }))).toContain("초안");
    expect(existingText(form({ existing: { ncr_seq: 1, ncr_no: "NCR-2027-0031", detail_step_name: "결정대기", content: "x" } }))).toContain("NCR-2027-0031");
  });
});

describe("ctxWithPicked", () => {
  const picked = { joint_seq: 17, joint_no: "HPEV-CW-017", defect_rev: 1 };
  it("대상이 비면 고른 이음을 채운다", () => {
    expect(ctxWithPicked({ wo_seq: 1, targets: [] }, picked).targets).toEqual([{ target_kind: "이음", joint_seq: 17, target_no: "HPEV-CW-017", defect_rev: 1, qty: 1 }]);
    expect(ctxWithPicked({ wo_seq: 1 }, picked).targets).toHaveLength(1);
  });
  it("대상이 있거나 고른 이음이 없으면 그대로", () => {
    const c = { wo_seq: 1, targets: [{ target_kind: "피스" }] };
    expect(ctxWithPicked(c, picked)).toBe(c);
    const d = { wo_seq: 1, targets: [] };
    expect(ctxWithPicked(d, null)).toBe(d);
  });
});

describe("savedLines", () => {
  it("message만, 또는 더한 대상·담지 못한 대상을 덧붙인다", () => {
    expect(savedLines({ message: "m" })).toEqual(["m"]);
    expect(savedLines({ message: "m", added: [], uncovered: [] })).toEqual(["m"]);
    expect(savedLines({ message: "m", added: ["J-1", "J-2"], uncovered: ["J-3"] })).toEqual(["m", "대상 2건을 더했습니다: J-1, J-2", "담지 못한 대상: J-3"]);
  });
});
