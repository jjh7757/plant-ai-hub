// 모니터링 "보안 점검" 탭의 계산(AI 31). 묶음과 줄은 허브가 모아서 주므로(op/monitor_security.py), 여기서는 화면에 보일 말과 고름만 만든다.
import type { SecurityGroup, SecurityRow } from "../api";
import { STALE } from "./monitor";

export const OFF = "설정되지 않음";
const SECURITY_HEADS = ["fw:", "remote:", "mailauth:", "dlp:", "cert:"];

/** 보안 점검 탭이 다루는 수집기 점검인가(구성도의 "자리 없는 점검" 줄에서 이 탭으로 잇는다). */
export const isSecurityCheck = (id: string): boolean => SECURITY_HEADS.some((h) => id.startsWith(h));

/** 구성도 탭의 자리 없는 점검 중 이 탭에서도 보이는 것이 있는가. */
export const hasSecurityLoose = (bad: { check_id: string }[]): boolean => bad.some((c) => isSecurityCheck(c.check_id));

/** 줄의 상태. 정상·하인데 수집이 끊긴 점검은 "수집 안 됨", 설정되지 않은 줄은 그대로. */
export function rowLevel(r: Pick<SecurityRow, "level" | "stale" | "off">): string {
  if (r.off) return OFF;
  return r.stale && (r.level === "정상" || r.level === "하") ? STALE : r.level;
}

/** 묶음 머리에 쓰는 상태. 점검이 없는 묶음은 허브가 "설정되지 않음"으로 준다. */
export const groupLevel = (g: SecurityGroup): string => g.level;

/** 묶음 머리 오른쪽 글. */
export const recentText = (n: number): string => `최근 24시간 경보 ${n}건`;

/** 묶음의 작은 그래프: 현황의 방화벽 차단·원격 로그인 실패를 다시 쓴다. 다른 묶음은 없다. */
export const CHART_OF: Record<string, { key: string; title: string; unit: string }> = {
  fw: { key: "firewall", title: "방화벽 차단", unit: "건" },
  remote: { key: "remote", title: "원격 로그인 실패", unit: "회" },
};

/** 보안 묶음의 체험을 시작했을 때 열 탭. 운영 체험은 열지 않는다(null). */
export const tabAfterStart = (group: string | null | undefined): "security" | null => (group === "보안" ? "security" : null);


/** 구성도에서 이 탭으로 잇는 문구. */
export const LINK_TEXT = "보안 점검 탭에서 보기";

/** `map`이 있어도 보안 점검이 없으면(예전 허브) 탭을 숨긴다. */
export const hasSecurity = (d: { security?: unknown }): boolean => !!d.security;

