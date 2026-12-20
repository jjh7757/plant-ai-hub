import { describe, expect, it } from "vitest";
import { KEEP_MS, markEnded, monitorTarget, readStored, refreshLabel, refreshMs, secondsSince, stageOf, startStored, stageText } from "./drillFlow";

const m = (status: string, alerts: number) => ({ status, alerts });

describe("단계 판단", () => {
  it("경보가 없으면 경보 기다림", () => expect(stageOf({ running: 5, seq: 5, mine: m("대기", 0), open: 0 })).toBe("wait"));
  it("경보가 묶였으면 조사 중(대기든 조사중이든)", () => {
    expect(stageOf({ running: 5, seq: 5, mine: m("대기", 1), open: 1 })).toBe("working");
    expect(stageOf({ running: 5, seq: 5, mine: m("조사중", 3), open: 3 })).toBe("working");
  });
  it("완료 뒤 이상이 남았으면 조사 끝, 0이면 정상으로 돌아옴", () => {
    expect(stageOf({ running: null, seq: 5, mine: m("완료", 1), open: 2 })).toBe("done");
    expect(stageOf({ running: null, seq: 5, mine: m("완료", 1), open: 0 })).toBe("back");
    expect(stageOf({ running: null, seq: 5, mine: m("완료", 1), open: null })).toBe("done");  // 모니터링을 아직 못 읽었으면 정상이라 하지 않는다
  });
  it("실패", () => expect(stageOf({ running: null, seq: 5, mine: m("실패", 0), open: 0 })).toBe("failed"));
  it("다른 방문자의 조사가 돌고 있으면 내 것이 어떻든 다른 방문자", () => {
    expect(stageOf({ running: 9, seq: null, mine: null, open: 0 })).toBe("other");
    expect(stageOf({ running: 9, seq: 5, mine: m("완료", 1), open: 0 })).toBe("other");
  });
  it("아무것도 없으면 없음", () => {
    expect(stageOf({ running: null, seq: null, mine: null, open: 0 })).toBe("none");
    expect(stageOf({ running: null, seq: 5, mine: null, open: 0 })).toBe("none");
  });
});

describe("세션 저장소", () => {
  it("읽고 쓴다", () => expect(readStored(JSON.stringify(startStored(7)), 1000)).toEqual({ seq: 7, ended: null }));
  it("깨진 글이나 없는 값은 null", () => {
    for (const raw of [null, "", "{", "[]", '{"seq":"7"}', '{"seq":1.5}']) expect(readStored(raw, 0)).toBeNull();
  });
  it("끝난 때를 처음 한 번만 적는다", () => {
    const s = startStored(7);
    expect(markEnded(s, "wait", 100)).toBe(s);
    expect(markEnded(s, "working", 100)).toBe(s);
    const e = markEnded(s, "done", 100);
    expect(e).toEqual({ seq: 7, ended: 100 });
    expect(markEnded(e, "back", 200)).toBe(e);
    expect(markEnded(s, "failed", 50).ended).toBe(50);
  });
  it("끝난 지 10분이 지나면 지운다, 안 끝났으면 오래돼도 남긴다", () => {
    const raw = JSON.stringify({ seq: 7, ended: 1000 });
    expect(readStored(raw, 1000 + KEEP_MS - 1)).not.toBeNull();
    expect(readStored(raw, 1000 + KEEP_MS)).toBeNull();
    expect(readStored(JSON.stringify(startStored(7)), 1000 + 3 * KEEP_MS)).not.toBeNull();
  });
  it("다른 문제를 시작하면 앞의 것을 덮는다", () => expect(startStored(8)).toEqual({ seq: 8, ended: null }));
});

describe("갱신 간격", () => {
  it("체험이 돌거나 띠가 남아 있으면 5초, 아니면 1분", () => {
    expect(refreshMs(null, null)).toBe(60_000);
    expect(refreshMs(3, null)).toBe(5_000);
    expect(refreshMs(null, startStored(3))).toBe(5_000);
  });
  it("단추 글", () => { expect(refreshLabel(5_000)).toBe("5초"); expect(refreshLabel(60_000)).toBe("1분"); });
});

describe("그 밖의 규칙", () => {
  it("지난 초", () => {
    const asOf = "2026-12-20T10:00:30";  // 서버의 두 시각은 같은 시간대 없는 한국 시각이다
    expect(secondsSince("2026-12-20T10:00:00", asOf)).toBe(30);
    expect(secondsSince("2026-12-20 10:00:00", "2026-12-20 10:00:35")).toBe(35);
    expect(secondsSince("2026-12-20T10:00:00+09:00", "2026-12-20T10:00:30+09:00")).toBe(30);
    expect(secondsSince("2026-12-20T10:00:40", asOf)).toBe(0);  // 거꾸로면 0
    expect(secondsSince(null, asOf)).toBe(0);
    expect(secondsSince("2026-12-20T10:00:00", null)).toBe(0);
    expect(secondsSince("엉터리", asOf)).toBe(0);
  });
  it("옛 주소는 실제 장애만 모니터링으로 보낸다", () => {
    const cases = [{ case: "erpconf", live: true }, { case: "old", live: false }];
    expect(monitorTarget("erpconf", cases)).toBe("/monitor?start=erpconf");
    expect(monitorTarget("old", cases)).toBeNull();
    expect(monitorTarget("없음", cases)).toBeNull();
    expect(monitorTarget(null, cases)).toBeNull();
  });
  it("띠 글은 수집기가 감지하고 에이전트가 조사한다고 쓴다", () => {
    const all = (["wait", "working", "done", "back", "other"] as const).map((s) => stageText(s, "업무 ERP를 멈췄습니다", 12)!);
    expect(all.map((t) => t.body).join("")).not.toMatch(/AI가|감지/);
    expect(stageText("working", undefined, 0)!.body).toBe("운영 수집기가 이상을 잡아 경보를 냈습니다. 경보 조사 에이전트가 원인을 조사하고 있습니다.");
    expect(stageText("wait", "업무 ERP를 멈췄습니다", 12)!.body).toContain("업무 ERP를 멈췄습니다. 운영 수집기가 10초마다");
    expect(stageText("none", undefined, 0)).toBeNull();
    expect(stageText("failed", undefined, 0)).toBeNull();  // 실패는 조사 건의 실패 문장을 쓴다
  });
});
