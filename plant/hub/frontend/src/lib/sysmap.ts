// 모니터링 "시스템 구성" 탭의 계산(AI 30). 허브가 점검을 상자에 이어서 주므로(op/monitor_map.py), 여기서는 상자 글과 고른 상자의 점검 목록만 만든다.
import type { IncidentPath, MonitorCheck, MonitorMap } from "../api";
import { dt } from "./format";
import { stateColor } from "./monitor";

export type BoxState = "정상" | "주의" | "이상" | "수집 끊김" | "점검 없음";
const RANK: Record<string, number> = { 정상: 0, 하: 1, 중: 3, 상: 4 };
const GRAY = "#8c8f94";

/** 상자 색. 정상·주의·이상은 `State`와 같은 색(초록·노랑·빨강)이고, 끊김과 점검 없음은 회색이다. */
export const boxColor = (s: BoxState): string => (s === "정상" ? stateColor("정상") : s === "주의" ? stateColor("하") : s === "이상" ? stateColor("상") : GRAY);

/** 상자 하나의 상태와 아래 작은 글. 점검이 이어지지 않은 상자는 정상이 아니라 "점검 없음"이다. */
export function boxView(m: MonitorMap, id: string): { state: BoxState; note: string } {
  const n = m.nodes.find((x) => x.id === id);
  return n ? { state: n.level, note: n.note } : { state: "점검 없음", note: "점검 없음" };
}

/** 상자를 고르면 오른쪽 칸에 보일 점검들: 나쁜 것부터, 같으면 이름순. */
export function checksOf(m: MonitorMap, id: string): MonitorCheck[] {
  const ids = new Set(m.nodes.find((x) => x.id === id)?.checks ?? []);
  return m.checks.filter((c) => ids.has(c.check_id)).sort((a, b) => rank(b) - rank(a) || a.check_id.localeCompare(b.check_id));
}
const rank = (c: MonitorCheck) => (c.stale && (RANK[c.level] ?? 0) < 2 ? 2 : RANK[c.level] ?? 0);

/** 구성도에 자리가 없는 점검 중 정상이 아닌 것. 모두 정상이면 빈 목록. */
export const looseBad = (m: MonitorMap): MonitorCheck[] =>
  m.checks.filter((c) => m.loose.includes(c.check_id) && (c.level !== "정상" || c.stale)).sort((a, b) => rank(b) - rank(a) || a.check_id.localeCompare(b.check_id));

/** 그림 밑 한 줄. 점검 주기가 응답에 있을 때만 몇 초마다인지 쓴다. 실시간이라고 쓰지 않는다. */
export function footnote(everySec: number | null | undefined, receivedAt: string | null): string {
  const last = receivedAt ? `마지막 수집 ${dt(receivedAt, true)}` : "아직 수집한 결과가 없습니다";
  return everySec ? `운영 수집기가 ${everySec}초마다 점검합니다. ${last}` : `운영 수집기가 점검한 결과입니다. ${last}`;
}

/** 구성 그림 부품이 쓰는 모양(경로 없이 상자만). */
export const plain = (m: MonitorMap): IncidentPath => ({ rows: m.rows, outside: [], marks: [], hops: [] });
