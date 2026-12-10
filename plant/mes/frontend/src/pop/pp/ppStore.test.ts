import { describe, expect, it } from "vitest";
import { getPpState, pollFor, resetPp, setMainState } from "./ppStore";
import type { MainResp } from "./ppApi";

const main = { selected: null } as unknown as MainResp;

describe("주기적 읽기 구분 (01 7.5절)", () => {
  it("setMainState가 마지막 읽기가 주기적이었는지 남긴다", () => {
    resetPp();
    setMainState(main, "", true);
    expect(getPpState().lastReloadWasPoll).toBe(true);
    setMainState(main);
    expect(getPpState().lastReloadWasPoll).toBe(false);
  });
  it("pollFor: 새 읽기가 주기적이었을 때만 true", () => {
    expect(pollFor(1, { reloadSeq: 2, lastReloadWasPoll: true })).toEqual({ poll: true, seq: 2 });
    expect(pollFor(1, { reloadSeq: 2, lastReloadWasPoll: false }).poll).toBe(false);
  });
  it("pollFor: 새 읽기가 없으면(처음 마운트·사용자가 바꾼 값) 옛 값이 true여도 false", () => {
    expect(pollFor(2, { reloadSeq: 2, lastReloadWasPoll: true }).poll).toBe(false);
  });
});
