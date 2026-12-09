// 조회조건 그리기 보조: 탭별 조건, 기간 묶기, 조회 응답 합치기.
import type { Field, FieldType, Json, QueryResponse, TabDef } from "../api/types";
import { fromServer, type Row } from "./rows";

export type FieldGroup = { kind: "single"; field: Field } | { kind: "range"; from: Field; to: Field };

/** `tab`이 있는 조건은 그 탭이 열려 있을 때만 보인다. */
export const visibleForTab = (fields: Field[], activeTab: string) =>
  fields.filter((f) => !f.hidden && (!f.tab || f.tab === activeTab));

/** `{이름}_from`, `{이름}_to`가 같은 목록에 짝으로 있으면 한 묶음으로 만든다(규격 2.5절). */
export function groupRanges(fields: Field[]): FieldGroup[] {
  const byName = new Map(fields.map((f) => [f.name, f]));
  const used = new Set<string>();
  const out: FieldGroup[] = [];
  for (const f of fields) {
    if (used.has(f.name)) continue;
    const m = /^(.+)_from$/.exec(f.name);
    const to = m ? byName.get(`${m[1]}_to`) : undefined;
    if (to) { used.add(to.name); out.push({ kind: "range", from: f, to }); } else out.push({ kind: "single", field: f });
  }
  return out;
}

export interface SheetState { rows: Record<string, Row[]>; totals: Record<string, Json>; columns: Record<string, Field[] | undefined> }

/** 조회 응답을 시트 상태에 합친다. `reset`이면 응답에 없는 시트를 비우고, 아니면(왼쪽 목록에서 행을 고른 조회) 그대로 둔다. */
export function mergeQuerySheets(prev: SheetState, ids: string[], res: QueryResponse["sheets"] | undefined, reset: boolean): SheetState {
  const next: SheetState = { rows: { ...prev.rows }, totals: { ...prev.totals }, columns: { ...prev.columns } };
  for (const id of ids) {
    const r = res?.[id];
    if (!r) {
      if (reset) { next.rows[id] = []; delete next.totals[id]; next.columns[id] = undefined; }
      continue;
    }
    next.rows[id] = (r.rows ?? []).map(fromServer);
    if (r.total) next.totals[id] = r.total; else delete next.totals[id];
    next.columns[id] = r.columns;
  }
  return next;
}

// ---- multi: 쉼표로 이은 문자열 ↔ 고른 값 ----
export const parseMulti = (v: unknown): string[] => (typeof v === "string" && v ? v.split(",").map((x) => x.trim()).filter(Boolean) : []);
/** 고른 값을 선택지 순서대로 쉼표로 잇는다. 비면 null. */
export function joinMulti(picked: Iterable<string>, order: string[]): string | null {
  const set = new Set(picked);
  const known = order.filter((o) => set.has(o));
  const extra = [...set].filter((x) => !order.includes(x));
  const all = [...known, ...extra];
  return all.length ? all.join(",") : null;
}

// ---- type_from: 행마다 셀의 종류가 달라진다 ----
const FROM_TYPES: FieldType[] = ["check", "int", "text", "select", "multi"];
/** 그 행의 값에 따라 셀의 종류와 선택지를 정한다. 값은 종류와 상관없이 문자열로 주고받는다(check는 "1"/"0"). */
export function resolveCol(col: Field, row: Json): Field {
  if (!col.type_from) return col;
  const t = String(row[col.type_from] ?? "") as FieldType;
  const type = FROM_TYPES.includes(t) ? t : "text";
  const opts = col.options_from ? row[col.options_from] : undefined;
  return { ...col, type, options: Array.isArray(opts) ? (opts as Field["options"]) : col.options, as_string: true };
}

// ---- password: 응답에 오지 않아야 하고, 저장이 끝나면 비운다 ----
export function stripPasswords(fields: Field[], data: Json): Json {
  const names = fields.filter((f) => f.type === "password").map((f) => f.name);
  if (!names.length) return data;
  const out = { ...data };
  for (const n of names) delete out[n];
  return out;
}

// ---- 탭에 놓인 머리 항목 ----
export const tabOfHeadField = (tabs: TabDef[], name: string) => tabs.find((t) => t.head_fields?.includes(name))?.id;
export const tabOfSheet = (tabs: TabDef[], sid: string) => tabs.find((t) => t.blocks.includes(sid) || t.left?.includes(sid))?.id;
