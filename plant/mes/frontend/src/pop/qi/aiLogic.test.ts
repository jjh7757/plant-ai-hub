// AI 선판독 화면 로직(AI 09 5.2·5.3절): [선판독 순] 정렬, 영상 위 흔적 상자 비율 좌표, 처음 여는 영상의 표시 끔.
import { describe, expect, it } from "vitest";
import { aiCellText, aiLine, aiShowDefault, markBoxes, sortNdeJoints } from "./inspLogic";

const j = (joint_no: string, ai_rank?: number, repair_rev: number | null = 0) => ({ joint_no, repair_rev, ai_rank });

describe("선판독 정렬", () => {
  it("기본은 이음번호 순", () => {
    expect(sortNdeJoints([j("B-002", 0), j("A-010", 2), j("A-002", 1)], "number").map((x) => x.joint_no)).toEqual(["A-002", "A-010", "B-002"]);
  });
  it("[선판독 순]은 흔적있음 → 확인불가·결과 없음 → 흔적없음, 같으면 이음번호", () => {
    const rows = [j("A-1", 2), j("A-2", 0), j("A-3", 1), j("A-4"), j("A-5", 0), j("A-6", 2)];
    expect(sortNdeJoints(rows, "ai").map((x) => x.joint_no)).toEqual(["A-2", "A-5", "A-3", "A-4", "A-1", "A-6"]);
  });
  it("원본 배열을 바꾸지 않는다", () => {
    const rows = [j("A-2", 2), j("A-1", 0)];
    sortNdeJoints(rows, "ai");
    expect(rows.map((x) => x.joint_no)).toEqual(["A-2", "A-1"]);
  });
});

describe("흔적 상자", () => {
  const ai = { marks: [{ x: 100, y: 50, w: 200, h: 100, score: 0.8123, kind: "기공" }], img_w: 1000, img_h: 500 };
  it("원본 화소를 비율(%)로 바꾼다 — 화면 크기와 상관없다", () => {
    const [b] = markBoxes(ai);
    expect(b).toEqual({ left: 10, top: 10, width: 20, height: 20, label: "기공 0.81" });
  });
  it("영상 밖으로 나가는 상자는 잘라 낸다", () => {
    const [b] = markBoxes({ ...ai, marks: [{ x: 950, y: 450, w: 200, h: 200, score: null, kind: null }] });
    expect(b.left).toBe(95); expect(b.width).toBe(5); expect(b.top).toBe(90); expect(b.height).toBe(10); expect(b.label).toBe("흔적");
  });
  it("원본 크기를 모르면 그리지 않는다", () => {
    expect(markBoxes({ ...ai, img_w: null })).toEqual([]);
    expect(markBoxes(null)).toEqual([]);
  });
});

describe("처음 여는 영상", () => {
  it("처음이면 표시를 끈 채로, 다시 열면 켠 채로", () => {
    expect(aiShowDefault({ first_view: true })).toBe(false);
    expect(aiShowDefault({ first_view: false })).toBe(true);
    expect(aiShowDefault(undefined)).toBe(false);
  });
});

describe("글", () => {
  it("선판독 칸", () => {
    expect(aiCellText({ ai_text: "흔적 2" })).toBe("흔적 2");
    expect(aiCellText({ ai_text: null })).toBe("—");
  });
  it("영상 아래 한 줄", () => {
    expect(aiLine({ status: "흔적있음", reason: null, marks: [{ x: 0, y: 0, w: 1, h: 1, score: 0.5, kind: null }], film_score: 0.71 })).toBe("AI 선판독: 흔적 1곳 · 점수 0.71");
    expect(aiLine({ status: "확인불가", reason: "띠없음", marks: [], film_score: null })).toBe("선판독 없음(확인불가 · 띠없음)");
    expect(aiLine({ status: "꺼짐", reason: null, marks: [], film_score: null })).toBe("선판독 없음(꺼짐)");
    expect(aiLine(null)).toBe("선판독 대기 중");
  });
});
