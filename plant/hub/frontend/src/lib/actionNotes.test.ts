import { describe, expect, it } from "vitest";
import type { ActionKind } from "../api";
import { KIND } from "./actions";
import { ACTION_NOTES, actionNote } from "./actionNotes";

describe("조치 참고·위험 문장", () => {
  const kinds = Object.keys(KIND) as ActionKind[];  // 화면이 아는 조치 종류는 `KIND`에 모두 있다
  it("조치 종류마다 참고와 위험 문장이 있다", () => {
    expect(kinds).toHaveLength(7);
    for (const k of kinds) {
      const n = actionNote(k);
      expect(n, k).not.toBeNull();
      expect(n!.ref.length, k).toBeGreaterThan(10);
      expect(n!.risk.length, k).toBeGreaterThan(10);
    }
    expect(Object.keys(ACTION_NOTES).sort()).toEqual([...kinds].sort());
  });
  it("문장은 존댓말로 끝난다", () => {
    for (const n of Object.values(ACTION_NOTES)) for (const t of [n.ref, n.risk]) expect(/(니다|요)\.$/.test(t), t).toBe(true);
  });
  it("모르는 종류는 null이라 칸을 그리지 않는다", () => {
    expect(actionNote("모르는조치")).toBeNull();
    expect(actionNote("")).toBeNull();
    expect(actionNote("toString")).toBeNull();
    expect(actionNote("constructor")).toBeNull();
  });
  it("되돌릴 수 없는 조치는 위험 문장에 그 말이 있다", () => {
    expect(ACTION_NOTES.파일정리.risk).toContain("되돌릴 수 없습니다");
    for (const k of kinds.filter((x) => !KIND[x].undo)) expect(ACTION_NOTES[k].risk.length).toBeGreaterThan(0);
  });
});
