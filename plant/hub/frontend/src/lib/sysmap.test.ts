import { describe, expect, it } from "vitest";
import type { MonitorCheck, MonitorMap } from "../api";
import { boxColor, boxView, checksOf, footnote, looseBad } from "./sysmap";

const chk = (check_id: string, level = "정상", stale = false): MonitorCheck => ({
  check_id, source: "서버점검", category: null, asset: null, level, title: `${check_id} 제목`, since: null, checked_at: "2026-12-20T10:00:10", stale, metrics: {}, suspect: false,
});
const m: MonitorMap = {
  rows: [{ name: "업무 시스템", nodes: [{ id: "erp", name: "ERP", hosts: [] }, { id: "pms", name: "PMS", hosts: [] }] }],
  nodes: [{ id: "erp", level: "이상", note: "ERP 응답 없음", checks: ["svc:erp", "svc:erp-db", "sql:x"] }],
  loose: ["fw:repeat", "dlp:scanner"], every_sec: 10,
  checks: [chk("svc:erp", "상"), chk("svc:erp-db"), chk("sql:x", "중"), chk("fw:repeat"), chk("dlp:scanner", "상")],
};

describe("시스템 구성 탭 계산", () => {
  it("점검이 없는 상자는 정상이 아니라 점검 없음이다", () => {
    expect(boxView(m, "pms")).toEqual({ state: "점검 없음", note: "점검 없음" });
    expect(boxView(m, "erp")).toEqual({ state: "이상", note: "ERP 응답 없음" });
    expect(boxColor("점검 없음")).not.toBe(boxColor("정상"));
    expect(boxColor("수집 끊김")).not.toBe(boxColor("정상"));
  });
  it("고른 상자의 점검은 나쁜 것부터 나온다", () => {
    expect(checksOf(m, "erp").map((c) => c.check_id)).toEqual(["svc:erp", "sql:x", "svc:erp-db"]);
    expect(checksOf(m, "pms")).toEqual([]);
  });
  it("자리 없는 점검은 정상이 아닌 것만 보인다", () => {
    expect(looseBad(m).map((c) => c.check_id)).toEqual(["dlp:scanner"]);
    expect(looseBad({ ...m, checks: [chk("fw:repeat")] })).toEqual([]);
    expect(looseBad({ ...m, checks: [chk("fw:repeat", "정상", true)] }).map((c) => c.check_id)).toEqual(["fw:repeat"]);
  });
  it("그림 밑 글은 주기가 있을 때만 몇 초마다인지 쓰고 실시간이라 하지 않는다", () => {
    expect(footnote(10, "2026-12-20T10:00:10")).toBe("운영 수집기가 10초마다 점검하고, 상태가 바뀌면 바로, 바뀌지 않으면 5분마다 허브로 보냅니다. 허브가 마지막으로 받은 때 2026-12-20 10:00:10");
    expect(footnote(null, "2026-12-20T10:00:10")).toBe("운영 수집기가 점검하고, 상태가 바뀌면 바로, 바뀌지 않으면 5분마다 허브로 보냅니다. 허브가 마지막으로 받은 때 2026-12-20 10:00:10");
    expect(footnote(10, null)).not.toMatch(/실시간/);
  });
});
