import { describe, expect, it } from "vitest";
import { LIVE, liveText } from "./live";

describe("실제로 일으키는 문제의 글", () => {
  it("문제마다 단추와 영향이 있고 온전한 문장이다", () => {
    expect(Object.keys(LIVE)).toEqual(["erpconf", "dblog", "disklog", "planted", "dns", "dlp-mistake", "dlp-stolen"]);
    for (const t of Object.values(LIVE)) {
      expect(t.button.length).toBeGreaterThan(3);
      for (const s of [t.harm, t.origin, t.back]) expect(s).toMatch(/[.]$/);
    }
    expect(LIVE.dblog.button).toBe("DB 로그 채우기");
    expect(LIVE.disklog.button).toBe("디스크 채우기");
  });
  it("ERP를 멈춘 문제만 ERP를 쓸 수 없다고 말한다", () => {
    expect(LIVE.erpconf.harm).toContain("ERP를 쓸 수 없습니다");
    for (const t of Object.values(LIVE)) expect(t.origin + t.harm + t.did).not.toMatch(/실습용|이미 |막았|보내졌습니다\./);  // 시작 전 목록에 보이는 글은 일어날 일로, 사실대로(별도 장비라는 것을 숨기지 않는다)
    expect(LIVE.dblog.harm).toContain("ERP는 계속 쓸 수 있습니다");
    expect(liveText("없는-문제")).toBeUndefined();
    for (const c of ["planted", "dns", "dlp-mistake", "dlp-stolen"]) expect(LIVE[c].harm).toContain("업무 화면에는 영향이 없습니다");
  });
});
