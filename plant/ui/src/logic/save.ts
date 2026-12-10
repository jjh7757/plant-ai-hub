// 저장 요청 만들기, 422 오류 되짚기, 새 문서 기본값, 코드도움 값 채우기.
import type { Field, Json, ScreenDef, ServerFieldError, UserInfo } from "../api/types";
import { todayString } from "./format";
import type { Row, RowState } from "./rows";

export interface SaveRequest {
  head: Json | null;
  sheets: Record<string, Json[]>;
}

export interface BuiltSave {
  request: SaveRequest;
  /** 시트별로 요청에 실은 행의 rid 순서. 422의 `row`는 요청의 행 순서라서 이 표로 화면 행을 찾는다. */
  refs: Record<string, string[]>;
  /** 보낼 변경이 있는가. 머리·시트 모두 그대로면 false. */
  hasChanges: boolean;
}

export function buildSaveRequest(
  def: Pick<ScreenDef, "head" | "sheets">,
  head: { data: Json; state: RowState },
  sheets: Record<string, Row[]>,
): BuiltSave {
  const refs: Record<string, string[]> = {};
  const out: Record<string, Json[]> = {};
  let hasChanges = head.state !== "";
  for (const sh of def.sheets ?? []) {
    const list: Json[] = [];
    const rids: string[] = [];
    for (const r of sheets[sh.id] ?? []) {
      if (r.state === "") continue;
      list.push({ ...r.data, _state: r.state });
      rids.push(r.rid);
    }
    out[sh.id] = list;
    refs[sh.id] = rids;
    if (list.length) hasChanges = true;
  }
  const headBody: Json | null = def.head
    ? head.state ? { ...head.data, _state: head.state } : { ...head.data }
    : null;
  return { request: { head: headBody, sheets: out }, refs, hasChanges };
}

export interface MappedErrors {
  /** 조회조건 항목 이름 → 메시지 */
  cond: Record<string, string>;
  /** 액션 입력 창 항목 이름 → 메시지 */
  params: Record<string, string>;
  /** 머리 항목 이름 → 메시지 */
  head: Record<string, string>;
  /** 시트 id → rid → 항목 이름 → 메시지 */
  sheets: Record<string, Record<string, Record<string, string>>>;
  /** 칸을 가리키지 못하는 오류 문장 */
  general: string[];
}

export const emptyErrors = (): MappedErrors => ({ cond: {}, params: {}, head: {}, sheets: {}, general: [] });

export function mapErrors(errors: ServerFieldError[] | undefined, refs: Record<string, string[]>): MappedErrors {
  const m = emptyErrors();
  for (const e of errors ?? []) {
    if (e.block === "head" && e.field) { m.head[e.field] ??= e.message; continue; }
    if ((e.block === "cond" || e.block === "params") && e.field) { m[e.block][e.field] ??= e.message; continue; }
    const rid = e.row != null ? refs[e.block]?.[e.row] : undefined;
    if (rid && e.field) {
      const rows = (m.sheets[e.block] ??= {});
      (rows[rid] ??= {})[e.field] ??= e.message;
      continue;
    }
    m.general.push(e.row != null && e.block !== "head" ? `${e.block} ${e.row + 1}행: ${e.message}` : e.message);
  }
  return m;
}

/** 새 문서·새 행의 기본값. 규격의 `default` 낱말을 로그인한 사람의 값으로 푼다. */
export interface DefaultCtx { cond?: Json; head?: Json }

export function resolveDefault(field: Field, user: UserInfo | null, now = new Date(), ctx: DefaultCtx = {}): Json {
  const d = field.default;
  if (d === undefined || d === null) return {};
  if (typeof d !== "string") return { [field.name]: d };
  const base = field.name.replace(/_seq$/, "");
  // `@cond.{이름}`·`@head.{이름}`: 지금 조회조건이나 머리의 값. 코드도움 칸이면 _cd·_no·_nm도 함께 가져온다.
  const ref = /^@(cond|head)\.(.+)$/.exec(d);
  if (ref) {
    const src = (ref[1] === "cond" ? ctx.cond : ctx.head) ?? {};
    const out: Json = {};
    if (ref[2] in src) out[field.name] = src[ref[2]];
    if (field.type === "help") {
      const rb = ref[2].replace(/_seq$/, "");
      for (const suffix of ["cd", "no", "nm"]) if (`${rb}_${suffix}` in src) out[`${base}_${suffix}`] = src[`${rb}_${suffix}`];
    }
    return out;
  }
  const fromUser = (key: string): Json => {
    if (!user) return {};
    const out: Json = {};
    const v = user[`${key}_seq`];
    if (v !== undefined) out[field.name] = v;
    for (const suffix of ["cd", "no", "nm"]) {
      const x = user[`${key}_${suffix}`];
      if (x !== undefined && field.type === "help") out[`${base}_${suffix}`] = x;
    }
    return out;
  };
  // 오늘은 서버가 알려 준 날짜(`user.today`)가 있으면 그것을 쓴다. 서버가 시연 기준일로 날짜를 옮겼을 때 화면의 기본값도 따라가게 한다.
  const today = typeof user?.today === "string" && /^\d{4}-\d{2}-\d{2}$/.test(user.today) ? user.today : todayString(now);
  switch (d) {
    case "today": return { [field.name]: today };
    case "this_month": return { [field.name]: today.slice(0, 7).replace("-", "") };
    case "my_biz_unit": return fromUser("biz_unit");
    case "my_acc_unit": return fromUser("acc_unit");
    case "my_dept": return fromUser("dept");
    case "my_emp": return fromUser("emp");
    default: return { [field.name]: d };
  }
}

export function resolveDefaults(fields: Field[], user: UserInfo | null, now = new Date(), ctx: DefaultCtx = {}): Json {
  const out: Json = {};
  for (const f of fields) Object.assign(out, resolveDefault(f, user, now, ctx));
  return out;
}

/** 코드도움 결과 행으로 이 화면의 칸을 채울 값(규격 2.5절).
 *  help_map이 없으면 코드도움 종류 기준으로: `{종류}_seq` → 그 칸, `{종류}_cd`(또는 `_no`) → `{칸 이름에서 _seq를 뗀 것}_cd`(`_no`), `{종류}_nm` → `…_nm`.
 *  help_map은 그 밖의 칸까지 채울 때만 더해 쓴다. */
export function helpFill(field: Field, picked: Json): Json {
  const patch: Json = {};
  const kind = field.help ?? field.name.replace(/_seq$/, "");
  const base = field.name.replace(/_seq$/, "");
  if (`${kind}_seq` in picked) patch[field.name] = picked[`${kind}_seq`];
  for (const suffix of ["cd", "no", "nm"]) {
    if (`${kind}_${suffix}` in picked) patch[`${base}_${suffix}`] = picked[`${kind}_${suffix}`];
  }
  for (const [from, to] of Object.entries(field.help_map ?? {})) if (from in picked) patch[to] = picked[from];
  return patch;
}

/** 코드도움 요청의 ctx: 고정 인자 `help_params`에 `help_ctx` 칸들의 값(행 → 머리 → 조회조건 순)을 더한다.
 *  `help_ctx` 칸 값이 비어 있으면 같은 이름의 고정 인자를 남긴다. */
export function helpContext(field: Field, row: Json | null, head: Json, cond: Json): Json {
  const out: Json = { ...(field.help_params ?? {}) };
  for (const n of field.help_ctx ?? []) {
    const v = row?.[n] ?? head[n] ?? cond[n];
    if ((v !== undefined && v !== null && v !== "") || !(n in out)) out[n] = v;
  }
  return out;
}

/** help 칸에 보이는 코드 글자의 칸 이름 후보: `{이름}_cd` → `{이름}_no` 순. */
export function helpCodeKey(field: Field, data: Json): string {
  const base = field.name.replace(/_seq$/, "");
  if (`${base}_cd` in data) return `${base}_cd`;
  if (`${base}_no` in data) return `${base}_no`;
  return `${base}_cd`;
}
export const helpNameKey = (field: Field) => `${field.name.replace(/_seq$/, "")}_nm`;

/** 머리의 키 칸으로 문서 키를 만든다. 키가 비었으면 null(아직 저장 안 된 문서). */
export function keyOf(keys: string[], data: Json): Json | null {
  const key: Json = {};
  for (const k of keys) {
    const v = data[k];
    if (v === undefined || v === null || v === "") return null;
    key[k] = v;
  }
  return keys.length ? key : null;
}

/** 위쪽 붉은 상자에 보일 문장들. 같은 문장은 한 번만, 빈 문장은 뺀다. */
export const uniqueMessages = (...msgs: string[]): string[] => msgs.filter((m, i, a) => !!m && a.indexOf(m) === i);
