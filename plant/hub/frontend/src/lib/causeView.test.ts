import { describe, expect, it } from "vitest";
import type { EvidenceItem } from "../api";
import { causeParagraphs, observations } from "./causeView";
import { modelCause } from "./investigate";

const model = modelCause([
  "로그 백업 중단 (가능성 높음)", "손댈 대상: erp-db",
  "새벽 2시에 로그 백업이 중단됨", "이어서 로그 사용률이 높아졌음",
  "· 근거: 로그 백업이 실패함 [R0123456789ab]", "· 근거: 근거 없는 줄",
  "허브가 근거 하나를 지움",
])!;

describe("근거 원인 글", () => {
  it("모델 원인이 있으면 그 설명 줄만 문단으로 쓴다", () => {
    expect(causeParagraphs(model, [{ name: "다른 원인", likelihood: "낮음", pros: ["규칙 줄"], cons: [] }])).toEqual(["새벽 2시에 로그 백업이 중단됐습니다.", "이어서 로그 사용률이 높아졌습니다."]);
  });
  it("모델 원인이 없으면 규칙 판정의 첫 원인 근거 줄을 쓴다", () => {
    expect(causeParagraphs(null, [{ name: "가", likelihood: "있음", pros: ["접속이 차단됨"], cons: ["반대"] }, { name: "나", likelihood: "낮음", pros: ["다른 줄"], cons: [] }])).toEqual(["접속이 차단됐습니다."]);
  });
  it("자료가 없으면 아무것도 지어내지 않는다", () => {
    expect(causeParagraphs(null, [])).toEqual([]);
    expect(causeParagraphs(null, [{ name: "가", likelihood: "있음", pros: [], cons: [] }])).toEqual([]);
  });
  it("관찰은 근거 기록의 시각을 붙이고 없으면 시각만 비운다", () => {
    const items = [{ ref: "R0123456789ab", available: true, tool_cd: "rec.logs", value: { occurred_at: "2026-12-19T02:03:04", level: "경고", text: "백업 실패" } } as unknown as EvidenceItem];
    const o = observations(model, items);
    expect(o).toHaveLength(2);
    expect(o[0]).toMatchObject({ at: "02:03:04", text: "로그 백업이 실패했습니다." });
    expect(o[1]!.at).toBe("");
    expect(observations(null, items)).toEqual([]);
  });
});
