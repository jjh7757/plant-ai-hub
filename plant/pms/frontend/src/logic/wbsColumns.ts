// WBS 표의 열 설정과 칸 글자, 고칠 수 있는 칸 판정 (02 5.3절 표의 열). 열의 이름·순서·너비는 백엔드 정의(`def.sheets[tasks].columns`)가 정한다.
import type { Field, Json } from "@plant/ui";
import { assigneeText } from "./assignees";
import { hasChildren, predText, type Dep, type WRow } from "./wbs";

export type EditKind = "text" | "int" | "date" | "pred" | "assign" | "type" | "flag" | "proc" | "unit" | "approver" | "deliv" | "check";

export interface ColCfg { name: string; label: string; w: number; edit?: EditKind; num?: boolean }

/** 필드보기의 기본(★) 열 */
export const DEFAULT_VISIBLE = ["disp_id", "task_name", "task_type_cd", "task_flag_cd", "status_cd", "plan_days", "plan_from", "plan_to", "act_from", "act_to", "done_rate", "pred_text", "assignee_text"];

const EDIT: Record<string, EditKind> = {
  task_name: "text", task_type_cd: "type", task_flag_cd: "flag", plan_days: "int", plan_from: "date", plan_to: "date", pred_text: "pred", assignee_text: "assign",
  proc_cd: "proc", unit_seq: "unit", approver_user_seq: "approver", deliv_text: "deliv", is_milestone: "check",
};
const NUM = new Set(["disp_id", "plan_days", "done_rate", "total_float", "plan_mh"]);

/** 정의의 보이는 열을 표의 열로. `approver_text`처럼 정의에서 숨긴 보조 열은 들어오지 않는다. */
export function buildColumns(defCols: Field[]): ColCfg[] {
  return defCols.filter((c) => !c.hidden).map((c) => ({ name: c.name, label: c.label, w: c.width && c.width > 12 ? c.width : 90, edit: EDIT[c.name], num: NUM.has(c.name) }));
}

/** 칸의 글자. 값이 없으면 빈 글자. ID는 위에서 아래 순서(PROJECT 행 1)로 이 화면이 매긴다. */
export function cellText(name: string, r: WRow, i: number, rows: WRow[], deps: Dep[]): string {
  const v: Json = r.v;
  const s = (x: unknown) => (x === null || x === undefined ? "" : String(x));
  switch (name) {
    case "disp_id": return String(i + 1);
    case "wbs_no": return r.isNew ? "" : s(v.wbs_no);
    case "task_type_cd": return s(v.task_type);
    case "task_flag_cd": return s(v.task_flag);
    case "status_cd": return s(v.status);
    case "prog_status_cd": return s(v.prog_status);
    case "proc_cd": return s(v.proc);
    case "unit_seq": return s(v.unit_nm);
    case "dept_seq": return s(v.dept_nm);
    case "approver_user_seq": return s(v.approver_text);
    case "pred_text": return predText(rows, deps, r.key);
    case "assignee_text": return assigneeText(v.assignees);
    case "done_rate": return v.done_rate === null || v.done_rate === undefined || v.done_rate === "" ? "" : `${Math.round(Number(v.done_rate))}%`;
    case "plan_mh": return v.plan_mh === null || v.plan_mh === undefined ? "" : Number(v.plan_mh).toLocaleString();
    case "is_milestone": return v.is_milestone ? "◆" : "";
    default: return s(v[name]);
  }
}

/** 이 칸을 지금 고칠 수 있는가. `canRow`는 편집 중이고 그 행이 편집 범위(in_scope)인지. 요약 행의 날짜·기간·선행은 서버가 계산하므로 막는다. */
export function isEditable(col: ColCfg, r: WRow, i: number, rows: WRow[], o: { editing: boolean; canApprover: boolean }): boolean {
  if (!o.editing || !col.edit || i === 0) return false;
  if (!r.v.in_scope) return false;
  const summary = hasChildren(rows, i);
  switch (col.edit) {
    case "int": case "date": case "check": case "pred": return !summary;
    case "approver": return o.canApprover && !r.v.is_gate_task;
    case "unit": case "deliv": return !summary || col.edit === "unit";
    default: return true;
  }
}

/** 고친 칸 표시(노란 바탕)에 쓰는 이 열의 실제 칸 이름 */
export const dirtyFieldOf = (name: string): string => (name === "deliv_text" ? "deliv_kind_seq" : name === "assignee_text" ? "assignees" : name);
