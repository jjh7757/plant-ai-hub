// 05-09 납기·출하 일정 타임라인의 순수 계산. 응답의 모양은 백엔드 `mf/screens/s0509.py`·`mf/due_view.py` 머리 주석이 정답이다.
import type { BadgeDef, Json } from "@plant/ui";
import { isDate } from "./timeline";

export interface TlRow {
  unit_seq: number; pjt_seq?: number; row_kind: string; label?: string; at?: string | null;
  plan_from?: string | null; plan_to?: string | null; fc_from?: string | null; fc_to?: string | null;
  state?: string | null; tone?: string | null; task_seq?: number | null; task_key?: string | null; is_milestone?: boolean; [k: string]: unknown;
}

export interface UnitMarks {
  bars: TlRow[]; due: TlRow | null; origDue: TlRow | null; forecast: TlRow | null; gates: TlRow[]; deliv: TlRow | null;
}

/** 타임라인 줄을 호기(`unit_seq`)별로 모아 종류별로 나눈다. 모르는 종류(`row_kind`)는 버린다. */
export function groupByUnit(rows: TlRow[]): Map<number, UnitMarks> {
  const out = new Map<number, UnitMarks>();
  for (const r of rows) {
    if (typeof r.unit_seq !== "number") continue;
    let g = out.get(r.unit_seq);
    if (!g) { g = { bars: [], due: null, origDue: null, forecast: null, gates: [], deliv: null }; out.set(r.unit_seq, g); }
    switch (r.row_kind) {
      case "bar": g.bars.push(r); break;
      case "due": g.due = r; break;
      case "orig_due": g.origDue = r; break;
      case "forecast": g.forecast = r; break;
      case "gate": g.gates.push(r); break;
      case "deliv": g.deliv = r; break;
    }
  }
  return out;
}

/** 축을 정할 날짜들: 모든 표식·막대의 날짜와 호기 표의 납품예정일·예상 출하일. (조회 기간 머리값은 넓어서 쓰지 않는다.) */
export function timelineDates(rows: TlRow[], units: Json[]): string[] {
  const out: unknown[] = [];
  for (const r of rows) out.push(r.at, r.plan_from, r.plan_to, r.fc_from, r.fc_to);
  for (const u of units) out.push(u.deliv_plan_date, u.fc_ship_date);
  return out.filter(isDate);
}

/** 막대·표식의 색(백엔드 `tone`) */
export const TONE_COLOR: Record<string, string> = { gray: "#8d939a", yellow: "#d4a017", red: "#c0392b", green: "#2e8b57", orange: "#c77700", faint: "#c7ccd1" };
export const toneColor = (tone: string | null | undefined): string => TONE_COLOR[tone ?? ""] ?? TONE_COLOR.gray!;

/** 납기 판정 이름 → 배지 색 이름 */
export const JUDGE_BADGE: Record<string, "gray" | "yellow" | "red" | "orange" | "green" | "blue"> = { 예정: "gray", 주의: "yellow", 위험: "orange", 지연: "red", 납품: "blue", 정상: "green" };

/** 예상 출하일이 납품예정일보다 늦은가(여유가 음수). 값이 없으면 false. */
export const isLate = (floatDays: unknown): boolean => typeof floatDays === "number" && floatDays < 0;

// ---- 건수 배지(공용 틀의 배지와 같은 규칙. 공용이 내보내지 않아 여기에 둔다.)
export interface BadgeState { id: string | null; saved: Record<string, { had: boolean; value?: unknown }> }
export const NO_BADGE: BadgeState = { id: null, saved: {} };

const release = (cond: Json, st: BadgeState): Json => {
  const out: Json = { ...cond };
  for (const [k, s] of Object.entries(st.saved)) { if (s.had) out[k] = s.value; else delete out[k]; }
  return out;
};

/** 배지를 누른 뒤의 조회조건. 눌린 배지를 다시 누르면 풀리고, 다른 배지가 눌려 있었으면 먼저 푼다. */
export function pressBadge(cond: Json, badges: BadgeDef[], id: string, st: BadgeState): { cond: Json; state: BadgeState } {
  if (st.id === id) return { cond: release(cond, st), state: NO_BADGE };
  const b = badges.find((x) => x.id === id);
  if (!b) return { cond, state: st };
  const base = st.id ? release(cond, st) : cond;
  const saved: BadgeState["saved"] = {};
  const next: Json = { ...base };
  for (const [k, v] of Object.entries(b.cond)) { saved[k] = k in base ? { had: true, value: base[k] } : { had: false }; next[k] = v; }
  return { cond: next, state: { id, saved } };
}
