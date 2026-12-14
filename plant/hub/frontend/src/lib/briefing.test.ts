import { describe, expect, it } from "vitest";
import type { BriefingDetail } from "../api";
import { listOf, normalizeSections, pickSections, plainTitle, splitCauses, splitFindings } from "./briefing";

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
});

describe("글로 온 구역 나누기", () => {
  it("번호·붙임표 줄은 목록으로, 섞인 줄은 글로 둔다", () => {
    expect(listOf(["1. 가", "2. 나"])).toEqual({ kind: "ol", items: ["가", "나"] });
    expect(listOf(["- 가"])).toEqual({ kind: "ul", items: ["가"] });
    expect(listOf(["1. 가", "나"])).toEqual({ kind: null, items: ["1. 가", "나"] });
    expect(listOf([]).kind).toBe(null);
  });
  it("원인 후보를 원인마다 나누고 꼴이 다른 줄은 남긴다", () => {
    const r = splitCauses(["1. 그 서비스만 멈춤 (가능성 높음)", "· 근거: 서버는 정상입니다.", "· 반대: DB도 느림", "2. 망(회선) 장애 (가능성 낮음)", "맞는 근거가 없는 후보: DB 장애"]);
    expect(r.causes).toEqual([
      { name: "그 서비스만 멈춤", likelihood: "높음", pros: ["서버는 정상입니다."], cons: ["DB도 느림"] },
      { name: "망(회선) 장애", likelihood: "낮음", pros: [], cons: [] },
    ]);
    expect(r.rest).toEqual(["맞는 근거가 없는 후보: DB 장애"]);
  });
  it("상·중·하 구역을 표 하나로 모으되 꼴이 다르면 그대로 둔다", () => {
    const sec = (title: string, lines: string[]) => ({ title, lines, columns: [], rows: [], model: false });
    const r = splitFindings([sec("상", ["1. [백업] erp 실패"]), sec("중", ["없음"]), sec("하", ["꼴이 다른 줄"]), sec("서버·백업", ["가"])]);
    expect(r.findings).toEqual([{ level: "상", area: "백업", text: "erp 실패" }]);
    expect(r.rest.map((s) => s.title)).toEqual(["하", "서버·백업"]);
    expect(splitFindings([sec("상", ["없음"])]).none).toBe(true);
    expect(splitFindings([sec("상", ["해당 항목이 없습니다."])]).none).toBe(true);
    expect(splitFindings([sec("상", ["꼴이 다른 줄"]), sec("하", ["해당 항목이 없습니다."])]).none).toBe(false);
  });
  it("모델 의견 머리표를 뗀 제목", () => {
    expect(plainTitle("[모델 의견] 요약 (사내 모델)")).toBe("요약 (사내 모델)");
    expect(plainTitle("[모델 의견]")).toBe("모델 의견");
  });
});
