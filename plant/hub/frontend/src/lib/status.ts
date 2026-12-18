// 상태 이름 → 표시 모양과 화면에 보일 말. 열쇠는 서버 코드값의 이름(설계서 글자) 그대로이고, 화면에는 `label`로 바꿔 보인다.

import { stateColor } from "./monitor";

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
  완료: "ok", 대기: "warn", 조사중: "info", "판정 전": "warn", 맞음: "ok", 다름: "bad", 모름: "",
  // 회로 차단기
  켬: "ok", 꺼짐: "bad", 닫힘: "ok", 반닫힘: "warn", 열림: "bad",
  // 브리핑 발송
  발송: "ok", 기록만: "info", 일부실패: "warn", 수신자없음: "warn", 시드처리: "info",
  // 승인된 작업 (AI 17)
  승인대기: "warn", 기간지남: "",
};

/** 서버의 코드값을 화면의 말로 바꾼다. 여기 없는 이름은 그대로 보인다. */
const LABELS: Record<string, string> = {
  요청됨: "승인 대기", 심사중: "심사 중", 실행중: "실행 중", 실행됨: "완료", 실행실패: "실행 실패",
  조사중: "조사 중", "판정 전": "판정 대기", 맞음: "원인 일치", 다름: "원인 불일치", 모름: "판단 보류",
  닫힘: "정상", 반닫힘: "복구 확인 중", 열림: "차단 중", 켬: "사용", 꺼짐: "중지", 잠김: "잠금",
  기록만: "미발송", 일부실패: "일부 실패", 수신자없음: "수신자 미지정", 시드처리: "시드에서 처리", 설치: "사용 중", 보냄: "전송", 안함: "미실시",
  "수집 안 됨": "수집 중단", "점검 없음": "미설정",
  승인대기: "승인 대기", 기간지남: "기간 종료",
};
export const label = (name: string | null | undefined): string => (name ? LABELS[name] ?? name : "");

export const toneOf = (name: string | null | undefined): Tone => (name ? TONES[name] ?? "" : "");

const DOTS: Record<Tone, string> = { ok: "#73BF69", warn: "#FF9830", bad: "#F2495C", info: "#5794F2", "": "#8c8f94" };
/** 상태 점의 색. 심각도(상·중·하)는 모니터링과 같은 색을 쓴다. */
export const dotColor = (name: string): string => (["상", "중", "하"].includes(name) ? stateColor(name) : DOTS[toneOf(name)]);

/** 승인 건 목록의 묶음(H07 탭). */
export const APPROVAL_TABS = [
  { key: "pending", label: "대기", states: ["요청됨"] },
  { key: "running", label: "진행 중", states: ["승인", "실행중"] },
  { key: "done", label: "완료", states: ["실행됨", "실행실패", "반려", "만료", "취소"] },
  { key: "all", label: "전체", states: [] as string[] },
] as const;

export type ApprovalTab = (typeof APPROVAL_TABS)[number]["key"];

export function inTab(tab: ApprovalTab, state: string): boolean {
  const t = APPROVAL_TABS.find((x) => x.key === tab);
  return !t || t.states.length === 0 || (t.states as readonly string[]).includes(state);
}
