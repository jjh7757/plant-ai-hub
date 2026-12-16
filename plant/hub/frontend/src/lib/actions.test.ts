import { describe, expect, it, vi } from "vitest";
import type { ActionRow } from "../api";
import { actionState, left, runAction } from "./actions";

const row = (o: Partial<ActionRow>): ActionRow => ({ action_seq: 7, kind: "주소차단", op: "적용", target: "10.0.0.9", minutes: 60, state: "대기",
  by: "서동민", requested_at: "2027-01-18T10:00:00", done_at: null, message: null, ...o });
const now = () => Promise.resolve();

describe("조치", () => {
  it("끝날 때까지 묻고 끝난 결과를 돌려준다", async () => {
    const read = vi.fn().mockResolvedValueOnce(row({ state: "실행중" })).mockResolvedValueOnce(row({ state: "성공" }));
    const slow = vi.fn();
    expect((await runAction(async () => row({}), read, slow, now)).state).toBe("성공");
    expect(read).toHaveBeenCalledTimes(2);
    expect(slow).not.toHaveBeenCalled();
  });
  it("실행기가 답하지 않으면 끝났다고 하지 않는다", async () => {
    const slow = vi.fn();
    expect((await runAction(async () => row({}), async () => row({}), slow, now)).state).toBe("대기");
    expect(slow).toHaveBeenCalledTimes(1);
  });
  it("남은 시간과 결과를 적는다", () => {
    expect([left(3599), left(5400), left(20), left(86400)]).toEqual(["1시간", "1시간 30분", "1분", "24시간"]);
    expect(actionState(row({ state: "성공", op: "해제" }))).toBe("서동민 님이 1월 18일 10:00에 해제했습니다.");
    expect(actionState(row({ state: "실패", message: "보호 주소입니다." }))).toBe("1월 18일 10:00에 실행하지 못했습니다. 보호 주소입니다.");
  });
});
