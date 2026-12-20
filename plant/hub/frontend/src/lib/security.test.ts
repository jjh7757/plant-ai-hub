import { describe, expect, it } from "vitest";
import type { SecurityGroup } from "../api";
import { CHART_OF, groupLevel, hasSecurity, hasSecurityLoose, isSecurityCheck, OFF, recentText, rowLevel, tabAfterStart } from "./security";

describe("보안 점검 탭 계산", () => {
  it("보안 묶음 체험을 시작하면 이 탭을 열고 운영 체험은 열지 않는다", () => {
    expect(tabAfterStart("보안")).toBe("security");
    expect(tabAfterStart("운영")).toBeNull();
    expect(tabAfterStart(undefined)).toBeNull();
  });
  it("설정되지 않은 줄은 정상으로 보이지 않는다", () => {
    expect(rowLevel({ level: OFF, off: true })).toBe(OFF);
    expect(rowLevel({ level: "정상", off: true })).toBe(OFF);
  });
  it("수집이 끊긴 정상·하는 수집 안 됨이고 상·중은 그대로 둔다", () => {
    expect(rowLevel({ level: "정상", stale: true })).toBe("수집 안 됨");
    expect(rowLevel({ level: "하", stale: true })).toBe("수집 안 됨");
    expect(rowLevel({ level: "상", stale: true })).toBe("상");
    expect(rowLevel({ level: "정상", stale: false })).toBe("정상");
  });
  it("묶음 상태는 허브가 준 값이고 건수 글은 점수나 백분율이 아니다", () => {
    const g: SecurityGroup = { key: "fw", label: "침입 시도", level: "중", recent_24h: 3, rows: [] };
    expect(groupLevel(g)).toBe("중");
    expect(recentText(g.recent_24h)).toBe("최근 24시간 경보 3건");
    expect(recentText(0)).not.toMatch(/%|점/);
  });
  it("그래프는 침입 시도와 원격 접속에만 있다", () => {
    expect(Object.keys(CHART_OF)).toEqual(["fw", "remote"]);
    expect(CHART_OF.fw!.key).toBe("firewall");
    expect(CHART_OF.remote!.key).toBe("remote");
  });
  it("구성도의 자리 없는 점검에 보안 점검이 있을 때만 링크를 건다", () => {
    expect(isSecurityCheck("fw:repeat") && isSecurityCheck("dlp:scanner") && isSecurityCheck("cert:mx:days")).toBe(true);
    expect(isSecurityCheck("backup:erp:full")).toBe(false);
    expect(hasSecurityLoose([{ check_id: "backup:erp:full" }])).toBe(false);
    expect(hasSecurityLoose([{ check_id: "backup:erp:full" }, { check_id: "fw:spoof" }])).toBe(true);
  });
  it("응답에 security가 없으면(예전 허브) 탭을 숨긴다", () => {
    expect(hasSecurity({})).toBe(false);
    expect(hasSecurity({ security: { groups: [], absent: [] } })).toBe(true);
  });
});
