// 배정현황(06-08·06-10) 트리의 순수 계산. 줄의 칸은 백엔드 `assign.py` 머리 주석을 따른다.
import type { Json } from "@plant/ui";

export interface AssignRow {
  row_id: string; parent_id?: string | null; level: number; kind: string; name: string; badge?: string | null;
  plan_days?: number | null; plan_from?: string | null; plan_to?: string | null; done_rate?: number | string | null; unit_pct?: number | null;
  status?: string | null; mh?: number | string | null; mh_prov?: string | boolean | null; task_cnt?: number | null; delay_cnt?: number | null;
  bar?: { from: string; to: string; act_from?: string | null; fc_to?: string | null; done_rate?: number | string | null; status?: string | null; is_critical?: boolean } | null;
  overlaps?: string[][] | null; mh_days?: string[] | null; bars?: string[][] | null;
  pjt_seq?: number | null; task_seq?: number | null; [k: string]: unknown;
}

/** 접힌 줄의 하위를 뺀 보이는 줄. `rows`는 깊이 우선 순서이고 `parent_id`로 상위를 가리킨다. */
export function visibleRows(rows: AssignRow[], collapsed: ReadonlySet<string>): AssignRow[] {
  const parent = new Map(rows.map((r) => [r.row_id, r.parent_id ?? null]));
  const hidden = (r: AssignRow): boolean => {
    for (let p = r.parent_id ?? null, guard = 0; p && guard < 20; p = parent.get(p) ?? null, guard++) if (collapsed.has(p)) return true;
    return false;
  };
  return rows.filter((r) => !hidden(r));
}

/** 하위가 있는 줄(접고 펼 수 있는 줄)의 id */
export const parentIds = (rows: AssignRow[]): Set<string> => new Set(rows.map((r) => r.parent_id).filter((x): x is string => !!x));

export type BarTone = "late" | "done" | "wait" | "run";
/** 상태 이름(03)에 따른 막대 색: 지연 빨강, 완료 파랑, 시작전 회색, 나머지(진행) 청록 */
export function barTone(status: string | null | undefined): BarTone {
  const s = status ?? "";
  if (s.includes("지연")) return "late";
  if (s.includes("완료")) return "done";
  if (s.includes("시작")) return "wait";
  return "run";
}

/** 완료율(숫자 또는 "40.0" 글)을 0~100 정수로. 모르면 0. */
export function pct(v: unknown): number {
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? Math.max(0, Math.min(100, n)) : 0;
}

/** 타임라인 축에 쓸 날짜들: 머리의 기간과 보이는 줄의 막대·구간 */
export function assignDates(head: Json | null, rows: AssignRow[]): string[] {
  const out: string[] = [];
  for (const k of ["date_from", "date_to"]) if (typeof head?.[k] === "string") out.push(head[k] as string);
  for (const r of rows) {
    if (r.bar) out.push(r.bar.from, r.bar.to, ...(r.bar.fc_to ? [r.bar.fc_to] : []), ...(r.bar.act_from ? [r.bar.act_from] : []));
    for (const [a, b] of r.bars ?? []) out.push(a!, b!);
  }
  return out.filter((d) => typeof d === "string");
}
