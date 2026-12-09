// 시트 행 상태 관리. 서버에서 온 행은 원본을 기억해 두었다가 바뀐 것만 U로 표시한다.
import type { Json } from "../api/types";

export type RowState = "" | "A" | "U" | "D";

export interface Row {
  rid: string;
  state: RowState;
  data: Json;
  /** 서버에서 받은 그대로의 값. 새 행(A)은 null. */
  orig: Json | null;
}

let seq = 0;
export const newRid = () => `r${++seq}`;

export const fromServer = (data: Json): Row => ({ rid: newRid(), state: "", data: { ...data }, orig: { ...data } });
export const newRow = (data: Json): Row => ({ rid: newRid(), state: "A", data: { ...data }, orig: null });

const same = (a: unknown, b: unknown) => (a ?? null) === (b ?? null);

/** 화면에 안 보이는 부가 키(…_nm 등)도 원본과 비교해야 코드도움으로 고른 값이 수정으로 잡힌다. */
function differs(data: Json, orig: Json): boolean {
  const keys = new Set([...Object.keys(data), ...Object.keys(orig)]);
  for (const k of keys) if (!same(data[k], orig[k])) return true;
  return false;
}

/** 값 여러 개를 한 번에 바꾼다(코드도움이 칸 여럿을 채울 때). 삭제 표시된 행은 고치지 않는다. */
export function patchRow(row: Row, patch: Json): Row {
  if (row.state === "D") return row;
  const data = { ...row.data, ...patch };
  if (row.state === "A") return { ...row, data };
  return { ...row, data, state: differs(data, row.orig ?? {}) ? "U" : "" };
}

/** 행삭제: 새 행은 그냥 지우고, 있던 행은 D로 표시한다. 이미 D인 행을 다시 누르면 되살린다. */
export function deleteRows(rows: Row[], rids: ReadonlySet<string>): Row[] {
  const out: Row[] = [];
  for (const r of rows) {
    if (!rids.has(r.rid)) { out.push(r); continue; }
    if (r.state === "A") continue;
    if (r.state === "D") {
      const restored = r.orig ? (differs(r.data, r.orig) ? "U" : "") : "A";
      out.push({ ...r, state: restored });
    } else out.push({ ...r, state: "D" });
  }
  return out;
}

/** 저장해야 할 변경이 있는가. */
export const isDirtyRows = (rows: Row[]) => rows.some((r) => r.state !== "");

/** 새 행 값에서 비워 둘 것과 기본값을 합친다. */
export const withDefaults = (defaults: Json, init?: Json): Json => ({ ...defaults, ...(init ?? {}) });

/** 머리의 변경 여부. 새 문서(A)이거나 원본과 값이 다르면 변경. */
export function headState(data: Json, orig: Json | null, isNew: boolean): RowState {
  if (isNew) return "A";
  if (!orig) return "";
  return differs(data, orig) ? "U" : "";
}
