// 처리 버튼의 요청 본문 만들기(`send`)와 응답의 `patch` 반영 (규격 2.6절).
import type { ActionDef, ActionPatch, Json, ScreenDef } from "../api/types";
import type { Row, RowState } from "./rows";
import { buildSaveRequest } from "./save";

export interface ActionInput {
  key?: Json | null;
  /** 고른 행(scope "rows"). `send`가 있는 버튼이면 행마다 `_rid`(화면 행 표지)를 붙여 보낸다 */
  rows?: Json[];
  params?: Json;
  /** 지금 조회조건(메뉴 고정 조건을 덮어쓴 값) */
  cond: Json;
  head: { data: Json; state: RowState };
  sheets: Record<string, Row[]>;
}

export interface BuiltAction {
  body: Json;
  /** 시트 값을 보냈을 때 422의 `row`를 화면 행으로 되짚는 표(저장과 같다). 안 보냈으면 빈 표 */
  refs: Record<string, string[]>;
}

/** `send`가 있는 버튼이 보낼 고른 행: 값에 화면 행 표지 `_rid`를 붙인다(patch가 키 없는 새 행도 되짚게). 없으면 값 그대로. */
export const actionRows = (a: ActionDef, rows: Row[]): Json[] =>
  rows.map((r) => (a.send?.length ? { ...r.data, _rid: r.rid } : r.data));

/** 버튼이 머리·시트의 저장 안 된 값을 보내는가. 그런 버튼은 "먼저 저장하세요"로 막지 않는다. */
export const sendsUnsaved = (a: ActionDef) => !!a.send?.some((x) => x === "head" || x === "sheets");

export function buildActionBody(a: ActionDef, def: Pick<ScreenDef, "head" | "sheets">, input: ActionInput): BuiltAction {
  const body: Json = {};
  if (a.scope === "doc" && input.key) body.key = input.key;
  if (input.rows) body.rows = input.rows;
  if (input.params) body.params = input.params;
  let refs: Record<string, string[]> = {};
  const send = a.send ?? [];
  if (send.includes("cond")) body.cond = { ...input.cond };
  if (send.includes("head") || send.includes("sheets")) {
    const built = buildSaveRequest(def, input.head, input.sheets);
    // 머리는 바뀌지 않았어도 전체 값을 싣는다(저장 요청과 같이 바뀌었으면 `_state`도 붙는다)
    if (send.includes("head")) body.head = built.request.head;
    if (send.includes("sheets")) {
      // 행마다 `_rid`를 붙인다. 키가 아직 없는 새 행(A)도 patch가 `_rid`로 되짚을 수 있다
      body.sheets = Object.fromEntries(Object.entries(built.request.sheets).map(([sid, list]) =>
        [sid, list.map((r, i) => ({ ...r, _rid: built.refs[sid]?.[i] }))]));
      refs = built.refs;
    }
  }
  return { body, refs };
}

const keyMatches = (keys: string[], row: Json, p: Json) =>
  keys.length > 0 && keys.every((k) => p[k] !== undefined && p[k] !== null && p[k] !== "" && String(row[k]) === String(p[k]));

/** patch 행이 이 화면 행을 가리키는가: `_rid`가 있으면 그것으로, 없으면 시트 키 칸 값이 모두 같은 행. */
const hits = (keys: string[], r: Row, p: Json) => (p._rid !== undefined && p._rid !== null ? p._rid === r.rid : keyMatches(keys, r.data, p));

/** 시트에 `patch.sheets`를 반영한다. 키가 같은 행(또는 `_rid`가 같은 행)의 값을 바꾸고 고친 행(U)으로 표시한다. 새 행(A)은 A 그대로,
 *  삭제 표시된 행(D)은 건드리지 않는다. 키가 맞는 행이 없는 patch 행은 버린다. */
export function patchSheets(
  sheetDefs: NonNullable<ScreenDef["sheets"]>, sheets: Record<string, Row[]>, patch: ActionPatch["sheets"],
): Record<string, Row[]> {
  if (!patch) return sheets;
  const next = { ...sheets };
  for (const [sid, list] of Object.entries(patch)) {
    const keys = sheetDefs.find((s) => s.id === sid)?.key ?? [];
    if (!next[sid]) continue;
    next[sid] = next[sid].map((r) => {
      if (r.state === "D") return r;
      const found = list.filter((p) => hits(keys, r, p));
      if (!found.length) return r;
      const data = { ...r.data };
      for (const p of found) {
        const { _rid, _state, ...vals } = p; void _rid; void _state;  // 표지와 상태는 값이 아니다
        Object.assign(data, vals);
      }
      return { ...r, data, state: r.state === "A" ? "A" : "U" };
    });
  }
  return next;
}

/** 머리에 `patch.head`를 반영한 값. */
export const patchHeadData = (data: Json, patch: ActionPatch["head"]): Json => (patch ? { ...data, ...patch } : data);
