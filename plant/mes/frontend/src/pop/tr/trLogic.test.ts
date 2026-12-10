import { describe, expect, it } from "vitest";
import { cardRows, cardTitle, normalizeCode, verifyTone } from "./trLogic";
import type { JointCard, LookupResp, TagPieceCard } from "./trApi";

const tag: TagPieceCard = {
  no: "MI202612180003", item_no: "P-1", item_name: "원형봉", spec: "SB 20", lot_no: "L-77", heat_no: "6A2107K", cert_no: "C-1", verify_result_name: "일치",
  status_name: "사용가능", remain_qty: "12.5", unit: "kg", location: "A-01", origin: null, input: null, joints: ["HPEV-CW-017"],
};

describe("normalizeCode", () => {
  it("앞뒤 공백을 떼고 빈 글은 null", () => {
    expect(normalizeCode("  MI202612180003-01 \n")).toBe("MI202612180003-01");
    expect(normalizeCode("   ")).toBeNull();
  });
});

describe("cardRows", () => {
  it("식별표: 5.17절 순서와 이름", () => {
    const rows = cardRows({ kind: "식별표", no: tag.no, card: tag });
    expect(rows.map((r) => r.label)).toEqual(["식별표 번호", "품명·규격", "LotNo", "용해번호", "성적서번호", "대조 결과", "상태", "남은 수량", "위치", "원 식별표", "원 피스", "투입", "모재로 쓰인 이음"]);
    expect(rows.find((r) => r.label === "품명·규격")!.value).toBe("원형봉 · SB 20");
    expect(rows.find((r) => r.label === "남은 수량")!.value).toBe("12.5 kg");
    expect(rows.find((r) => r.label === "원 식별표")!.value).toBe("—");
  });
  it("성적서번호는 서버가 감추면(null) 줄 자체가 없다", () => {
    expect(cardRows({ kind: "식별표", no: tag.no, card: { ...tag, cert_no: null } }).some((r) => r.label === "성적서번호")).toBe(false);
  });
  it("피스: 원 식별표와 원 피스 사슬, 투입", () => {
    const c: TagPieceCard = { ...tag, no: "MI202612180003-02", origin: { tag_no: "MI202612180003", parent_chain: ["MI202612180003-01"] }, input: { wo_no: "WO-9", result_no: "R-3", input_at: "2026-12-16T09:30:00" }, joints: [] };
    const rows = cardRows({ kind: "피스", no: c.no, card: c });
    expect(rows[0]!.label).toBe("피스 번호");
    expect(rows.find((r) => r.label === "원 식별표")!.value).toBe("MI202612180003");
    expect(rows.find((r) => r.label === "원 피스")!.value).toBe("MI202612180003-01");
    expect(rows.find((r) => r.label === "투입")!.value).toBe("작업지시 WO-9 · 실적 R-3 · 2026-12-16 09:30:00");
    expect(rows.find((r) => r.label === "모재로 쓰인 이음")!.value).toBe("—");
  });
  it("생산 Lot", () => {
    const r: LookupResp = { kind: "생산Lot", no: "202612150002", card: { no: "202612150002", item_no: "X", item_name: "노즐", status_name: "완성", done_at: "2026-12-15", upper_wo_no: null } };
    expect(cardRows(r)).toEqual([
      { label: "LotNo", value: "202612150002" }, { label: "품명", value: "노즐" }, { label: "상태", value: "완성" }, { label: "완성일", value: "2026-12-15" }, { label: "상위 투입 작업지시", value: "—" },
    ]);
  });
  it("이음: 모재·검사 판정·열린 부적합은 빨강", () => {
    const c: JointCard = {
      no: "HPEV-CW-017", status_name: "보수중", repair_rev: 1, base_a: { no: "MI202612180003-01", heat_no: "6A2107K" }, base_b: { no: null, heat_no: null }, welders: ["K12", "K15"],
      wps: "WPS-01 Rev.2", last_insp_no: "QI-5", last_insp_judge: "불합격", open_ncr_no: "NCR-3",
    };
    const rows = cardRows({ kind: "이음", no: c.no, card: c });
    expect(rows.find((r) => r.label === "상태·차수")!.value).toBe("보수중 · 1차");
    expect(rows.find((r) => r.label === "모재 A")!.value).toBe("MI202612180003-01 (용해번호 6A2107K)");
    expect(rows.find((r) => r.label === "모재 B")!.value).toBe("—");
    expect(rows.find((r) => r.label === "용접사 스탬프")!.value).toBe("K12, K15");
    expect(rows.find((r) => r.label === "최근 검사번호·판정")).toMatchObject({ value: "QI-5 · 불합격", tone: "bad" });
    expect(rows.find((r) => r.label === "열린 부적합번호")).toMatchObject({ value: "NCR-3", tone: "bad" });
  });
});

describe("기타", () => {
  it("대조 결과 색", () => {
    expect(verifyTone("불일치")).toBe("bad");
    expect(verifyTone("일치")).toBe("ok");
    expect(verifyTone("해제")).toBe("warn");
    expect(verifyTone(null)).toBeUndefined();
  });
  it("카드 제목", () => { expect(cardTitle({ kind: "이음", no: "J-1" })).toBe("이음 J-1"); });
});
