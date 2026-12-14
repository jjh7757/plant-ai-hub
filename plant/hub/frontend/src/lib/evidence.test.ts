import { describe, expect, it } from "vitest";
import { evidenceRows } from "./evidence";
import { inTab, label, toneOf } from "./status";
import { bytes, dt, seconds } from "./format";

describe("승인 근거 표", () => {
  it("요청 시점 계정 상태와 재직을 줄로 만든다", () => {
    const rows = evidenceRows({ exists: true, status: "잠김", fail_count: 5, locked_at: "2027-01-19T09:00:00" }, "재직");
    expect(rows.map((r) => r.label)).toEqual(["계정 상태", "잠긴 시각", "로그인 실패", "재직 상태"]);
    expect(rows.find((r) => r.label === "계정 상태")?.warn).toBe(true);
    expect(rows.find((r) => r.label === "잠긴 시각")?.value).toBe("2027-01-19 09:00:00");
  });
  it("재직이 아니면 눈에 띄게 한다", () => {
    expect(evidenceRows(null, "퇴직").find((r) => r.label === "재직 상태")?.warn).toBe(true);
  });
});

describe("상태와 형식", () => {
  it("승인 탭 묶음", () => {
    expect(inTab("pending", "요청됨")).toBe(true);
    expect(inTab("pending", "실행됨")).toBe(false);
    expect(inTab("done", "취소")).toBe(true);
    expect(inTab("all", "아무거나")).toBe(true);
  });
  it("상태 색", () => {
    expect(toneOf("실행실패")).toBe("bad");
    expect(toneOf("모름")).toBe("");
  });
  it("코드값은 화면의 말로 바꾸고, 모르는 이름은 그대로 둔다", () => {
    expect(label("요청됨")).toBe("승인 대기");
    expect(label("run_not_open")).toBe("run_not_open");
    expect(label(null)).toBe("");
  });
  it("시각·크기·시간", () => {
    expect(dt("2027-01-19T07:30:12")).toBe("2027-01-19 07:30");
    expect(dt(null)).toBe("");
    expect(bytes(1536)).toBe("1.5 KB");
    expect(seconds(605)).toBe("10분 5초");
  });
});
