// 모니터링 화면의 조사 체험 흐름(AI 02 9.9.1절): 어느 단계인지 판단하는 규칙과, 이 브라우저가 시작한 조사 번호를 세션 저장소에 두는 규칙.
// 화면 그리기와 나눠 시험한다.

export type Stage = "none" | "wait" | "working" | "done" | "back" | "failed" | "other";

/** 이 브라우저가 시작한 조사 건의 상태. 조사 건 화면(`op/investigations/{번호}`)에서 필요한 값만. */
export interface Mine { status: string; alerts: number }

/**
 * 단계 판단.
 * - running: 체험 구역의 지금 도는 조사 번호(없으면 null), seq: 이 브라우저가 시작한 조사 번호
 * - mine: 그 조사 건(아직 못 읽었으면 null), open: 모니터링의 진행 중인 이상 수(아직 못 읽었으면 null)
 */
export function stageOf(a: { running: number | null; seq: number | null; mine: Mine | null; open: number | null }): Stage {
  if (a.running != null && a.running !== a.seq) return "other";  // 한 번에 하나만 돈다. 다른 방문자의 조사가 돌고 있다
  if (a.seq == null || !a.mine) return "none";
  const { status, alerts } = a.mine;
  if (status === "실패") return "failed";
  if (status === "완료") return a.open === 0 ? "back" : "done";
  return alerts === 0 ? "wait" : "working";  // 대기·조사중
}

export const ENDED: readonly Stage[] = ["done", "back", "failed"];
/** 띠를 남기는 시간(조사가 끝난 때부터) */
export const KEEP_MS = 10 * 60_000;

export interface Stored { seq: number; ended: number | null }
export const KEY = "drill-mine";

/** 세션 저장소의 글을 읽는다. 읽지 못하거나 끝난 지 10분이 지났으면 null. */
export function readStored(raw: string | null, now: number): Stored | null {
  if (!raw) return null;
  try {
    const v = JSON.parse(raw) as Partial<Stored>;
    if (typeof v.seq !== "number" || !Number.isInteger(v.seq)) return null;
    const ended = typeof v.ended === "number" ? v.ended : null;
    return ended != null && now - ended >= KEEP_MS ? null : { seq: v.seq, ended };
  } catch { return null; }
}

/** 새로 시작한 조사로 바꾼다(앞의 띠는 지워진다). */
export const startStored = (seq: number): Stored => ({ seq, ended: null });

/** 끝난 단계를 처음 본 때를 적는다. 이미 적었거나 아직 안 끝났으면 그대로. */
export function markEnded(s: Stored, stage: Stage, now: number): Stored {
  return s.ended == null && ENDED.includes(stage) ? { ...s, ended: now } : s;
}

/** 모니터링 갱신 간격. 체험이 돌거나 띠가 남아 있으면 5초, 평소에는 1분. */
export const FAST_MS = 5_000;
export const SLOW_MS = 60_000;
export const refreshMs = (running: number | null, stored: Stored | null): number => (running != null || stored != null ? FAST_MS : SLOW_MS);
export const refreshLabel = (ms: number): string => (ms >= SLOW_MS ? `${ms / 60_000}분` : `${ms / 1000}초`);

/** 서버가 준 시각 글(시간대 표시가 없을 수 있다). 두 글을 같은 방식으로 읽어 빼기만 하면 시간대와 상관없다. */
const serverMs = (s: string): number => Date.parse(/(Z|[+-]\d\d:?\d\d)$/.test(s) ? s : s.replace(" ", "T") + "Z");

/** 시작 시각부터 서버의 지금(`as_of`)까지 몇 초인지. 브라우저 시계를 쓰지 않는다. 읽지 못하면 0. */
export function secondsSince(since: string | null | undefined, asOf: string | null | undefined): number {
  if (!since || !asOf) return 0;
  const sec = Math.floor((serverMs(asOf) - serverMs(since)) / 1000);
  return Number.isNaN(sec) ? 0 : Math.max(0, sec);
}

/** 옛 주소 `/investigations?start=이름`을 어디로 보낼지. 실제 장애면 모니터링 화면, 아니면 null(조사 화면에서 그대로 시작). */
export const monitorTarget = (start: string | null, cases: { case: string; live: boolean }[]): string | null =>
  start && cases.some((c) => c.case === start && c.live) ? `/monitor?start=${encodeURIComponent(start)}` : null;

/** 단계 띠의 글 */
export function stageText(stage: Stage, did: string | undefined, sec: number): { title: string; body: string } | null {
  const made = did ? `${did}.` : "문제를 일으켰습니다.";
  switch (stage) {
    case "wait": return { title: "경보를 기다리고 있습니다", body: `${made} 운영 수집기가 10초마다 점검하고 있습니다. 이상을 잡으면 아래에 경보가 뜹니다. (${sec}초 지남)` };
    case "working": return { title: "조사하고 있습니다", body: "운영 수집기가 이상을 잡아 경보를 냈습니다. 경보 조사 에이전트가 원인을 조사하고 있습니다." };
    case "done": return { title: "조사를 마쳤습니다", body: "원인과 조치를 확인해 주세요." };
    case "back": return { title: "정상으로 돌아왔습니다", body: "모든 점검이 정상으로 돌아왔습니다." };
    case "other": return { title: "다른 방문자의 체험이 돌고 있습니다", body: "다른 방문자가 일으킨 문제를 조사하고 있습니다." };
    default: return null;
  }
}
