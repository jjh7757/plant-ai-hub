import { afterEach, describe, expect, it } from "vitest";
import { serverNow, serverNowLocal, serverToday, syncServerToday } from "./serverClock";

const at = (s: string) => new Date(s); // 시간대 없는 글자는 지역 시각

afterEach(() => syncServerToday(null));

describe("serverToday", () => {
  it("서버가 준 날짜가 있으면 그것", () => {
    expect(serverToday({ today: "2027-01-18" }, at("2026-12-11T09:00:00"))).toBe("2027-01-18");
  });
  it("없으면 브라우저 날짜", () => {
    expect(serverToday(null, at("2026-12-11T09:00:00"))).toBe("2026-12-11");
    expect(serverToday({ today: "잘못" }, at("2026-12-11T09:00:00"))).toBe("2026-12-11");
  });
  it("syncServerToday로 알려 두면 user 없이도 따르고, 자정을 넘겨도 같은 폭으로 옮긴다", () => {
    syncServerToday("2027-01-18", at("2026-12-11T23:00:00"));
    expect(serverToday(null, at("2026-12-11T23:30:00"))).toBe("2027-01-18");
    expect(serverToday(null, at("2026-12-12T00:10:00"))).toBe("2027-01-19");
  });
});

describe("serverNow", () => {
  it("날짜가 옮겨진 폭만큼 옮기고 시·분·초는 그대로", () => {
    const n = serverNow({ today: "2027-01-18" }, at("2026-12-11T09:05:07"));
    expect(n.getFullYear()).toBe(2027);
    expect([n.getMonth(), n.getDate(), n.getHours(), n.getMinutes(), n.getSeconds()]).toEqual([0, 18, 9, 5, 7]);
  });
  it("서버 날짜가 없으면 브라우저 시각 그대로", () => {
    const base = at("2026-12-11T09:05:07");
    expect(serverNow(null, base).getTime()).toBe(base.getTime());
  });
  it("일시끼리 빼는 계산에 쓰는 지역 시각 글자", () => {
    expect(serverNowLocal({ today: "2027-01-18" }, true, at("2026-12-11T09:05:07"))).toBe("2027-01-18T09:05:07");
    expect(serverNowLocal({ today: "2027-01-18" }, false, at("2026-12-11T09:05:07"))).toBe("2027-01-18T09:05");
  });
});
