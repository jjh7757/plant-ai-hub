// 상태 이름 → 표시 모양. 이름은 서버 코드값의 이름(설계서 글자) 그대로다.

export type Tone = "ok" | "warn" | "bad" | "info" | "";

const TONES: Record<string, Tone> = {
  // 승인 건 (01 5.1절)
  요청됨: "warn", 심사중: "warn", 중지: "bad", 승인: "info", 실행중: "info", 실행됨: "ok", 실행실패: "bad", 반려: "bad", 만료: "", 취소: "",
  // 에이전트 (01 3.2절)
  등록: "warn", 설치: "ok", 정지: "bad", 폐기: "",
  // 처리 결과·심각도
  성공: "ok", 경고: "warn", 실패: "bad", 통과: "ok",
  상: "bad", 중: "warn", 하: "info", 정보: "",
  // 경보 조사 (02 9절)
  대기: "warn", 조사중: "info", "판정 전": "warn", 맞음: "ok", 다름: "bad", 모름: "",
  // 회로 차단기
  닫힘: "ok", 반닫힘: "warn", 열림: "bad",
  // 브리핑 발송
  발송: "ok", 기록만: "info", 일부실패: "warn", 수신자없음: "warn",
};

export const toneOf = (name: string | null | undefined): Tone => (name ? TONES[name] ?? "" : "");

export const badgeClass = (name: string | null | undefined) => {
  const t = toneOf(name);
  return `badge${t ? ` badge-${t}` : ""}`;
};

/** 승인 건 목록의 묶음(H07 탭). */
export const APPROVAL_TABS = [
  { key: "pending", label: "대기", states: ["요청됨"] },
  { key: "running", label: "승인·실행중", states: ["승인", "실행중"] },
  { key: "done", label: "끝난 건", states: ["실행됨", "실행실패", "반려", "만료", "취소"] },
  { key: "all", label: "전체", states: [] as string[] },
] as const;

export type ApprovalTab = (typeof APPROVAL_TABS)[number]["key"];

export function inTab(tab: ApprovalTab, state: string): boolean {
  const t = APPROVAL_TABS.find((x) => x.key === tab);
  return !t || t.states.length === 0 || (t.states as readonly string[]).includes(state);
}
