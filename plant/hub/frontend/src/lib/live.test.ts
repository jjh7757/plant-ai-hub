import { describe, expect, it } from "vitest";
import { LIVE, liveText } from "./live";

describe("실제로 일으키는 문제의 글", () => {
  it("문제마다 단추와 영향이 있고 온전한 문장이다", () => {
    expect(Object.keys(LIVE)).toEqual(["erpconf", "dblog", "disklog"]);
    for (const t of Object.values(LIVE)) {
      expect(t.button.length).toBeGreaterThan(3);
      for (const s of [t.harm, t.origin, t.back]) expect(s).toMatch(/[.]$/);
    }
    expect(LIVE.dblog.button).toBe("DB 로그 채우기");
    expect(LIVE.disklog.button).toBe("디스크 채우기");
  });
  it("ERP를 멈춘 문제만 ERP를 쓸 수 없다고 말한다", () => {
    expect(LIVE.erpconf.harm).toContain("ERP를 쓸 수 없습니다");
    expect(LIVE.dblog.harm).toContain("ERP는 계속 쓸 수 있습니다");
    expect(liveText("dns")).toBeUndefined();
  });
});
