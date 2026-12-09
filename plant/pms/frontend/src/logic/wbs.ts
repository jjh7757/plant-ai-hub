// WBS 편집 표(02-06)의 순수 계산: 트리 평탄화, 선행 글 ↔ deps, 날짜 규칙, 행 이동, 저장 입력 만들기.
// 행은 깊이 우선 순서의 평평한 목록이고 계층은 `depth`로만 나타낸다(상위 = 바로 앞의 depth-1 행). 서버가 같은 표현으로 준다.
import type { Json } from "@plant/ui";
import { addDays, fmtDay, parseDay } from "./timeline";

export interface WRow {
  /** 있는 행은 task_key, 새 행은 화면이 만든 임시 이름(저장 요청의 `ref`) */
  key: string;
  isNew: boolean;
  depth: number;
  /** 서버가 준 칸(보여 주는 글 포함)과 고친 값 */
  v: Json;
  /** 고친 칸 이름(노란 바탕) */
  dirty: string[];
}
export interface Dep { pred: string; succ: string; dep_type: string; lag_days: number }

export const MAX_DEPTH = 6;
export const ROOT_DEPTH = 0;

export const fromServerRows = (rows: Json[]): WRow[] =>
  rows.map((r) => ({ key: String(r.task_key), isNew: false, depth: Number(r.depth ?? 0), v: { ...r }, dirty: [] }));
export const fromServerDeps = (rows: Json[]): Dep[] =>
  rows.map((d) => ({ pred: String(d.pred), succ: String(d.succ), dep_type: String(d.dep_type || "FS"), lag_days: Number(d.lag_days || 0) }));

// ---------------------------------------------------------------- 트리
export const indexOfKey = (rows: WRow[], key: string) => rows.findIndex((r) => r.key === key);

/** 상위 행의 index. 루트(PROJECT)는 -1. */
export function parentIndex(rows: WRow[], i: number): number {
  const d = rows[i]!.depth;
  if (d <= ROOT_DEPTH) return -1;
  for (let j = i - 1; j >= 0; j--) if (rows[j]!.depth < d) return j;
  return -1;
}
export const hasChildren = (rows: WRow[], i: number) => i + 1 < rows.length && rows[i + 1]!.depth > rows[i]!.depth;
/** i 행과 그 하위가 끝난 다음 index */
export function subtreeEnd(rows: WRow[], i: number): number {
  let j = i + 1;
  while (j < rows.length && rows[j]!.depth > rows[i]!.depth) j++;
  return j;
}
export const parentKeyOf = (rows: WRow[], i: number): string | null => {
  const p = parentIndex(rows, i);
  return p < 0 || rows[p]!.depth === ROOT_DEPTH ? null : rows[p]!.key; // STAGE는 PROJECT 바로 아래라 상위가 null(서버 규칙)
};

/** 접힌 행의 하위와 `level`(레벨별)보다 깊은 행을 뺀 보이는 행 index */
export function visibleIndexes(rows: WRow[], collapsed: ReadonlySet<string>, level: number | null): number[] {
  const out: number[] = [];
  let hideBelow = Infinity; // 이 깊이보다 깊은 행은 접힌 행의 하위
  for (let i = 0; i < rows.length; i++) {
    const r = rows[i]!;
    if (r.depth > hideBelow) continue;
    hideBelow = Infinity;
    if (level !== null && r.depth > level) continue;
    out.push(i);
    if (collapsed.has(r.key) && hasChildren(rows, i)) hideBelow = r.depth;
  }
  return out;
}

// ---------------------------------------------------------------- 선행 글 ↔ deps
/** 표의 ID(= 위에서 아래 순서, PROJECT 행이 1) */
export const idOf = (rows: WRow[], key: string, idBase = 1) => indexOfKey(rows, key) + idBase;

/** 선행작업 칸 글: `5`, `5+3`, `5-2`, 쉼표로 여럿(ID 순서) */
export function predText(rows: WRow[], deps: Dep[], succKey: string, idBase = 1): string {
  const ids = new Map(rows.map((r, i) => [r.key, i + idBase]));
  return deps.filter((d) => d.succ === succKey && ids.has(d.pred))
    .map((d) => ({ id: ids.get(d.pred)!, lag: d.lag_days }))
    .sort((a, b) => a.id - b.id)
    .map(({ id, lag }) => `${id}${lag > 0 ? "+" : ""}${lag || ""}`).join(", ");
}

export type PredParse = { ok: true; preds: { pred: string; lag: number }[] } | { ok: false; error: string };

/** 선행작업 칸에 쓴 글을 읽는다. 1차는 FS만이라 `SS`·`FF`·`SF`를 붙이면 거절한다. */
export function parsePredText(text: string, rows: WRow[], selfKey: string, idBase = 1): PredParse {
  const preds: { pred: string; lag: number }[] = [];
  const parts = text.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
  for (const part of parts) {
    if (/^\d+\s*(SS|FF|SF)/i.test(part)) return { ok: false, error: `"${part}": 1차에는 FS 관계만 쓸 수 있습니다.` };
    const m = /^(\d+)\s*(?:FS)?\s*(?:([+-])\s*(\d+))?$/i.exec(part);
    if (!m) return { ok: false, error: `"${part}": 선행작업은 5, 5+3, 5-2 처럼 ID와 지연 일수로 적습니다.` };
    const id = Number(m[1]);
    const target = rows[id - idBase];
    if (!target) return { ok: false, error: `ID ${id}인 작업이 없습니다.` };
    if (target.key === selfKey) return { ok: false, error: "자기 자신을 선행으로 둘 수 없습니다." };
    if (preds.some((p) => p.pred === target.key)) return { ok: false, error: `ID ${id}가 두 번 있습니다.` };
    preds.push({ pred: target.key, lag: m[2] ? (m[2] === "-" ? -1 : 1) * Number(m[3]) : 0 });
  }
  return { ok: true, preds };
}

/** 후속 행의 선행을 통째로 바꾼다. */
export const replaceDeps = (deps: Dep[], succKey: string, preds: { pred: string; lag: number }[]): Dep[] => [
  ...deps.filter((d) => d.succ !== succKey),
  ...preds.map((p) => ({ pred: p.pred, succ: succKey, dep_type: "FS", lag_days: p.lag })),
];
export const dropDepsOf = (deps: Dep[], keys: ReadonlySet<string>): Dep[] => deps.filter((d) => !keys.has(d.pred) && !keys.has(d.succ));

// ---------------------------------------------------------------- 날짜 규칙 (02 5.3절 편집 규칙 4, 7.2절)
const num = (v: unknown): number | null => (v === null || v === undefined || v === "" ? null : Number.isFinite(Number(v)) ? Number(v) : null);
const str = (v: unknown): string | null => (typeof v === "string" && v ? v.slice(0, 10) : null);

/** 말단 작업의 날짜 칸을 고친 결과(고쳐지는 칸의 새 값). 마일스톤은 기간 0, 시작 = 완료. 규칙을 어기면 error. */
export function editDates(v: Json, field: "plan_days" | "plan_from" | "plan_to" | "is_milestone", value: unknown): { patch: Json; error?: string } {
  let from = str(v.plan_from), to = str(v.plan_to), days = num(v.plan_days), ms = !!v.is_milestone;
  if (field === "is_milestone") {
    ms = !!value;
    if (ms) { days = 0; if (from) to = from; else if (to) from = to; }
    else { days = from && to ? parseDay(to) - parseDay(from) + 1 : 1; if (from && !to) to = from; }
  } else if (field === "plan_days") {
    const n = num(value);
    if (n === null || n < 0 || !Number.isInteger(n)) return { patch: {}, error: "기간은 0 이상의 정수여야 합니다." };
    if (n === 0 && !ms) return { patch: {}, error: "기간은 1일 이상이어야 합니다. (0일은 마일스톤)" };
    days = ms ? 0 : n;
    if (from) to = days > 0 ? addDays(from, days - 1) : from;
  } else if (field === "plan_to") {
    const d = str(value);
    if (!d) return { patch: { plan_to: null } };
    if (ms) { from = d; to = d; days = 0; }
    else {
      if (from && parseDay(d) < parseDay(from)) return { patch: {}, error: "계획완료가 계획시작보다 빠릅니다." };
      to = d; days = from ? parseDay(d) - parseDay(from) + 1 : days;
    }
  } else {
    const d = str(value);
    if (!d) return { patch: { plan_from: null } };
    from = d;
    if (ms) { to = d; days = 0; }
    else if (days && days > 0) to = addDays(d, days - 1);
    else if (to) { if (parseDay(to) < parseDay(d)) to = d; days = parseDay(to) - parseDay(d) + 1; }
  }
  return { patch: { plan_from: from, plan_to: to, plan_days: days, is_milestone: ms } };
}

/** 요약 행(하위가 있는 행)의 계획 날짜를 하위의 가장 이른 시작·가장 늦은 완료로 보인다(저장 때 서버가 다시 계산한다). */
export function rollUp(rows: WRow[]): WRow[] {
  const out = rows.map((r) => ({ ...r, v: { ...r.v } }));
  for (let i = out.length - 1; i >= 0; i--) {
    if (!hasChildren(out, i)) continue;
    let lo: string | null = null, hi: string | null = null;
    for (let j = i + 1; j < subtreeEnd(out, i); j++) {
      if (hasChildren(out, j)) continue; // 말단만(요약 행은 이미 하위로 계산됨)
      const f = str(out[j]!.v.plan_from), t = str(out[j]!.v.plan_to);
      if (f && (!lo || f < lo)) lo = f;
      if (t && (!hi || t > hi)) hi = t;
    }
    if (lo && hi) out[i]!.v = { ...out[i]!.v, plan_from: lo, plan_to: hi, plan_days: parseDay(hi) - parseDay(lo) + 1 };
  }
  return out;
}

/** 자동일정(7.4절 미리보기): FS 관계에서 후속의 시작이 `선행 완료 + 1 + 지연`보다 이르면 후속을 뒤로 민다(기간은 그대로). 서버가 저장 때 다시 계산한다. */
export function autoSchedule(rows: WRow[], deps: Dep[]): { rows: WRow[]; moved: string[] } {
  const out = rows.map((r) => ({ ...r, v: { ...r.v } }));
  const byKey = new Map(out.map((r) => [r.key, r]));
  const moved = new Set<string>();
  for (let pass = 0; pass < out.length + 1; pass++) {
    let changed = false;
    for (const d of deps) {
      const p = byKey.get(d.pred), s = byKey.get(d.succ);
      if (!p || !s) continue;
      const pTo = str(p.v.plan_to), sFrom = str(s.v.plan_from);
      if (!pTo || !sFrom) continue;
      const need = fmtDay(parseDay(pTo) + 1 + d.lag_days);
      if (sFrom < need) {
        const days = num(s.v.plan_days) ?? 1;
        const to = days > 0 ? addDays(need, days - 1) : need;
        s.v = { ...s.v, plan_from: need, plan_to: to };
        if (!s.dirty.includes("plan_from")) s.dirty = [...s.dirty, "plan_from", "plan_to"];
        moved.add(s.key); changed = true;
      }
    }
    if (!changed) break;
  }
  return { rows: rollUp(out), moved: [...moved] };
}

// ---------------------------------------------------------------- 행 만들기·이동
let seq = 0;
export const newKey = () => `new:${++seq}`;
export const resetNewKeySeq = (n = 0) => { seq = n; };

export function blankRow(depth: number, typeCd: string | null, typeName: string): WRow {
  return {
    key: newKey(), isNew: true, depth,
    v: { task_key: null, task_name: "", task_type_cd: typeCd, task_type: typeName, task_flag_cd: null, task_flag: null, plan_from: null, plan_to: null, plan_days: null,
      is_milestone: false, in_scope: true, hit: true, assignees: [], done_rate: null, status: null, is_critical: false, pred_text: "" },
    dirty: ["task_name"],
  };
}

/** 고른 행 아래(하위 다음)에 같은 수준의 새 행. PROJECT 행을 골랐으면 맨 아래에 STAGE 수준으로. */
export function addAfter(rows: WRow[], selKey: string | null, row: (depth: number) => WRow): { rows: WRow[]; key: string } {
  const i = selKey ? indexOfKey(rows, selKey) : rows.length - 1;
  const base = i < 0 ? rows.length - 1 : i;
  const depth = rows[base]!.depth === ROOT_DEPTH ? ROOT_DEPTH + 1 : rows[base]!.depth;
  const at = rows[base]!.depth === ROOT_DEPTH ? rows.length : subtreeEnd(rows, base);
  const r = row(depth);
  return { rows: [...rows.slice(0, at), r, ...rows.slice(at)], key: r.key };
}

const maxDepthOf = (rows: WRow[], i: number) => Math.max(...rows.slice(i, subtreeEnd(rows, i)).map((r) => r.depth));
const shift = (rows: WRow[], i: number, by: number): WRow[] =>
  rows.map((r, j) => (j >= i && j < subtreeEnd(rows, i) ? { ...r, depth: r.depth + by } : r));

/** 내리기: 바로 위 형제의 하위로. 위에 형제가 없거나 깊이 한도를 넘으면 error. */
export function indent(rows: WRow[], key: string): { rows: WRow[]; error?: string } {
  const i = indexOfKey(rows, key);
  if (i <= 1 || rows[i]!.depth <= ROOT_DEPTH) return { rows, error: "내릴 수 없는 행입니다." };
  if (rows[i]!.v.task_type === "STAGE") return { rows, error: "STAGE는 PROJECT 바로 아래에만 둘 수 있어 내릴 수 없습니다." };
  if (rows[i - 1]!.depth < rows[i]!.depth) return { rows, error: "바로 위에 같은 수준의 행이 있어야 내릴 수 있습니다." };
  if (maxDepthOf(rows, i) + 1 > MAX_DEPTH) return { rows, error: `깊이는 ${MAX_DEPTH}단까지입니다.` };
  return { rows: shift(rows, i, 1) };
}

/** 올리기: 상위의 형제로. 뒤따르던 같은 수준의 형제는 이 행의 하위가 된다(깊이 우선 표현의 결과). 깊이 2 이하는 올릴 수 없다(깊이 1은 STAGE만). */
export function outdent(rows: WRow[], key: string): { rows: WRow[]; error?: string } {
  const i = indexOfKey(rows, key);
  if (i < 0 || rows[i]!.depth <= ROOT_DEPTH + 2) return { rows, error: "더 올릴 수 없는 행입니다. (STAGE 바로 아래 행은 STAGE가 될 수 없습니다)" };
  return { rows: shift(rows, i, -1) };
}

/** 같은 수준 안에서 위·아래 형제와 자리를 바꾼다(하위 함께). */
export function moveSibling(rows: WRow[], key: string, dir: -1 | 1): { rows: WRow[]; error?: string } {
  const i = indexOfKey(rows, key);
  if (i < 1 || rows[i]!.depth <= ROOT_DEPTH) return { rows, error: "옮길 수 없는 행입니다." };
  const end = subtreeEnd(rows, i), d = rows[i]!.depth;
  if (dir === -1) {
    let j = i - 1;
    while (j >= 0 && rows[j]!.depth > d) j--;
    if (j < 1 || rows[j]!.depth !== d) return { rows, error: "더 위로 옮길 수 없습니다." };
    return { rows: [...rows.slice(0, j), ...rows.slice(i, end), ...rows.slice(j, i), ...rows.slice(end)] };
  }
  if (end >= rows.length || rows[end]!.depth !== d) return { rows, error: "더 아래로 옮길 수 없습니다." };
  const end2 = subtreeEnd(rows, end);
  return { rows: [...rows.slice(0, i), ...rows.slice(end, end2), ...rows.slice(i, end), ...rows.slice(end2)] };
}

/** 행과 그 하위를 뺀다. 뺀 행의 key 목록도 돌려준다. */
export function removeSubtree(rows: WRow[], key: string): { rows: WRow[]; removed: string[] } {
  const i = indexOfKey(rows, key);
  if (i <= 0) return { rows, removed: [] };
  const end = subtreeEnd(rows, i);
  return { rows: [...rows.slice(0, i), ...rows.slice(end)], removed: rows.slice(i, end).map((r) => r.key) };
}

// ---------------------------------------------------------------- 칸 고치기
const same = (a: unknown, b: unknown) => (a ?? null) === (b ?? null) || JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

/** 한 행의 칸을 고친다. 원래 값(`orig`)과 같아지면 고친 칸에서 뺀다. 새 행은 늘 고친 칸이다. */
export function patchRow(rows: WRow[], key: string, patch: Json, orig: ReadonlyMap<string, Json>): WRow[] {
  return rows.map((r) => {
    if (r.key !== key) return r;
    const o = orig.get(key);
    const dirty = new Set(r.dirty);
    for (const [k, val] of Object.entries(patch)) {
      if (!r.isNew && o && same(o[k], val)) dirty.delete(k); else dirty.add(k);
    }
    return { ...r, v: { ...r.v, ...patch }, dirty: [...dirty] };
  });
}

/** 저장하지 않은 바꿈이 있는가: 고친 칸, 새 행, 순서·깊이, 지운 행, 선행관계. */
export function isDirty(rows: WRow[], deps: Dep[], origRows: WRow[], origDeps: Dep[]): boolean {
  if (rows.some((r) => r.isNew || r.dirty.length)) return true;
  if (rows.length !== origRows.length) return true;
  if (rows.some((r, i) => r.key !== origRows[i]!.key || r.depth !== origRows[i]!.depth)) return true;
  const sig = (ds: Dep[]) => ds.map((d) => `${d.pred}>${d.succ}:${d.dep_type}:${d.lag_days}`).sort().join("|");
  return sig(deps) !== sig(origDeps);
}

// ---------------------------------------------------------------- 저장 입력 (백엔드 `edit.py` 머리 주석의 입력 모양)
const SEND_FIELDS = ["task_name", "task_type_cd", "task_flag_cd", "proc_cd", "unit_seq", "dept_seq", "is_milestone", "plan_from", "plan_to", "plan_days",
  "approver_user_seq", "deliv_kind_seq", "memo", "guide_text", "stage_seq"];

export interface SaveInput { rows: Json[]; keys: string[]; deps: Json[] }

/** PROJECT 행을 뺀 표 전체(위에서 아래 순서)와 선행관계 전체. 있는 행은 고친 칸만 싣고, 새 행은 모든 칸을 싣는다. */
export function buildSaveInput(rows: WRow[], deps: Dep[]): SaveInput {
  const out: Json[] = [], keys: string[] = [];
  rows.forEach((r, i) => {
    if (i === 0 || r.depth === ROOT_DEPTH) return;
    const summary = hasChildren(rows, i);
    const base: Json = r.isNew ? { ref: r.key } : { task_key: r.key };
    base.parent = parentKeyOf(rows, i);
    const send = (f: string) => {
      if (summary && ["plan_from", "plan_to", "plan_days"].includes(f)) return false; // 요약 행의 날짜는 서버가 계산한다
      return r.isNew ? f in r.v : r.dirty.includes(f);
    };
    for (const f of SEND_FIELDS) if (send(f)) base[f] = r.v[f] ?? null;
    if (r.isNew || r.dirty.includes("assignees")) {
      base.assignees = ((r.v.assignees as Json[] | undefined) ?? []).map((a) => ({ user_seq: a.user_seq, unit_pct: a.unit_pct ?? 100, is_main: !!a.is_main }));
    }
    out.push(base); keys.push(r.key);
  });
  return { rows: out, keys, deps: deps.map((d) => ({ pred: d.pred, succ: d.succ, dep_type: d.dep_type || "FS", lag_days: d.lag_days })) };
}

export interface RowErr { field: string | null; message: string }
/** 422의 `errors[]`(block `tasks`, row = 요청한 행 순서)를 행 key별로 모은다. block `deps`·그 밖은 `general`. */
export function mapSaveErrors(errors: { block: string; row?: number | null; field?: string | null; message: string }[], keys: string[]): { byRow: Map<string, RowErr[]>; general: string[] } {
  const byRow = new Map<string, RowErr[]>(), general: string[] = [];
  for (const e of errors) {
    const key = e.block === "tasks" && e.row != null ? keys[e.row] : undefined;
    if (key) byRow.set(key, [...(byRow.get(key) ?? []), { field: e.field ?? null, message: e.message }]);
    else general.push(e.message);
  }
  return { byRow, general };
}
/** 서버 오류의 칸 이름 → 표 열 이름 */
export const errColumn = (f: string | null): string => (f === "task_type" ? "task_type_cd" : f === "parent" ? "task_name" : f === "task_flag" ? "task_flag_cd" : f === "proc" ? "proc_cd" : f ?? "task_name");

// ---------------------------------------------------------------- 템플릿 편집(02-15) — 상대 일수 표
// 템플릿에는 PROJECT 행이 없다. 같은 계산을 쓰려고 맨 앞에 깊이 0의 가짜 뿌리 행을 두고(ID는 `idBase` 0으로 센다), 저장할 때는 뺀다.
export const TEMPLATE_ROOT = "__root";
export const fromTemplateRows = (rows: Json[], canEdit: boolean): WRow[] => [
  { key: TEMPLATE_ROOT, isNew: false, depth: 0, v: { task_name: "템플릿", in_scope: false, hit: true }, dirty: [] },
  ...rows.map((r): WRow => ({ key: String(r.tt_seq), isNew: false, depth: Number(r.depth ?? 1), v: { ...r, in_scope: canEdit, hit: true }, dirty: [] })),
];
export const fromTemplateDeps = (rows: Json[]): Dep[] =>
  rows.map((d) => ({ pred: String(d.pred), succ: String(d.succ), dep_type: String(d.dep_type || "FS"), lag_days: Number(d.lag_days || 0) }));

const TEMPLATE_FIELDS = ["task_name", "task_type_cd", "task_flag_cd", "stage_seq", "proc_cd", "dept_seq", "plan_days", "offset_days", "is_milestone", "unit_expand_yn",
  "approver_rule", "guide_text", "deliv_kind_seq"];

/** 템플릿 저장 입력(백엔드 `tmpl_edit.save_template`): 표 전체와 선행관계 전체. 있는 행은 `tt_seq`, 새 행은 `ref`. STAGE 행의 이름은 표준 STAGE가 정한다. */
export function buildTemplateInput(rows: WRow[], deps: Dep[]): SaveInput {
  const out: Json[] = [], keys: string[] = [];
  rows.forEach((r, i) => {
    if (i === 0) return;
    const b: Json = r.isNew ? { ref: r.key } : { tt_seq: Number(r.key) };
    b.parent = parentKeyOf(rows, i);
    for (const f of TEMPLATE_FIELDS) {
      if (f === "task_name" && r.v.task_type === "STAGE") continue;
      b[f] = r.v[f] ?? null;
    }
    out.push(b); keys.push(r.key);
  });
  return { rows: out, keys, deps: deps.map((d) => ({ pred: d.pred, succ: d.succ, dep_type: d.dep_type || "FS", lag_days: d.lag_days })) };
}

/** 템플릿 시작일을 0일로 둔 말단의 시작·끝 날(끝 포함). 선행이 있으면 FS + 지연, 없으면 시작 오프셋. 요약 행은 하위의 최소·최대(서버 `_gantt`와 같은 규칙). */
export function templateSpan(rows: WRow[], deps: Dep[]): Map<string, [number, number]> {
  const span = new Map<string, [number, number]>();
  const leaves = rows.filter((_, i) => i > 0 && !hasChildren(rows, i));
  const preds = new Map<string, { p: string; lag: number }[]>();
  for (const d of deps) preds.set(d.succ, [...(preds.get(d.succ) ?? []), { p: d.pred, lag: d.lag_days }]);
  const state = new Map<string, number>(); // 1 계산 중, 2 끝
  const calc = (r: WRow): [number, number] => {
    const got = span.get(r.key);
    if (got) return got;
    if (state.get(r.key) === 1) return [0, 0]; // 순환은 서버가 막는다. 화면은 멈추지 않게만 한다.
    state.set(r.key, 1);
    const pl = (preds.get(r.key) ?? []).filter((x) => leaves.some((l) => l.key === x.p));
    const days = r.v.is_milestone || Number(r.v.plan_days) === 0 ? 0 : Number(r.v.plan_days) || 1;
    let start = pl.length ? 0 : Number(r.v.offset_days) || 0;
    for (const { p, lag } of pl) start = Math.max(start, calc(leaves.find((l) => l.key === p)!)[1] + 1 + lag);
    const s: [number, number] = [start, days === 0 ? start : start + days - 1];
    span.set(r.key, s); state.set(r.key, 2);
    return s;
  };
  for (const l of leaves) calc(l);
  for (let i = rows.length - 1; i > 0; i--) {
    if (!hasChildren(rows, i)) continue;
    const kids = rows.slice(i + 1, subtreeEnd(rows, i)).map((r) => span.get(r.key)).filter((x): x is [number, number] => !!x);
    if (kids.length) span.set(rows[i]!.key, [Math.min(...kids.map((k) => k[0])), Math.max(...kids.map((k) => k[1]))]);
  }
  return span;
}
