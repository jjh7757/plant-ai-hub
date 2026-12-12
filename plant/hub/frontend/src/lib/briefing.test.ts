import { describe, expect, it } from "vitest";
import type { BriefingDetail } from "../api";
import { normalizeSections, pickSections, usedFallback } from "./briefing";

const base: BriefingDetail = {
  briefing_seq: 1, brief_date: "2027-01-19", run_id: "r1", agent_cd: "ops_morning", created_at: "2027-01-19T07:31:00",
  sections: [{ title: "[IT 운영 아침 점검] 2027-01-19", lines: ["상 1"] }, { title: "중", lines: ["P001 계정 로그인 실패"] }],
  shown: [{ title: "[IT 운영 아침 점검] 2027-01-19", lines: ["상 1"] }, { title: "중", lines: ["김도윤(150012) 계정 로그인 실패"] }],
  revealed_tokens: 1, model_used: false, model_note: null, model_note_shown: null, recipients: [], send_result: "기록만", evidence: [],
};

describe("브리핑 구역", () => {
  it("서버가 되돌린 본문이 있으면 그것을 보인다", () => {
    expect(pickSections(base, "shown")[1].lines).toEqual(["김도윤(150012) 계정 로그인 실패"]);
    expect(pickSections(base, "stored")[1].lines).toEqual(["P001 계정 로그인 실패"]);
    expect(pickSections({ ...base, shown: null }, "shown")[1].lines).toEqual(["P001 계정 로그인 실패"]);
  });
  it("표와 모델 의견 구역을 다듬는다", () => {
    const s = normalizeSections([
      { title: "숫자 표", lines: [], table: { columns: ["시스템", "실패"], rows: [["erp", 1], "잘못된 행"] } },
      { title: "[모델 의견]", lines: ["모델을 쓰지 않았음(차단 스위치 꺼짐)."] },
      { title: "[모델 의견] 먼저 볼 것", lines: ["하나"], model: true },
      null,
    ]);
    expect(s).toHaveLength(3);
    expect(s[0].rows).toEqual([["erp", "1"]]);
    expect(s[1].model).toBe(false); // 대체 경로 구역은 모델 글이 아니다
    expect(s[2].model).toBe(true);
  });
  it("모델을 쓰지 않았으면 대체 경로로 표시한다", () => {
    expect(usedFallback(base)).toBe(true);
    expect(usedFallback({ model_used: true })).toBe(false);
  });
});
