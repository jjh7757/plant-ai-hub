// P04-06 용접재료 불출·반납이 쓰는 POP API 호출과 응답 모양 (04 5.6절, 9.2절 `/api/v1/pop/wd/cons/…`).
import { PopApiError, popGet, popPost, popQs } from "../api";

export interface ConsTag {
  tag_seq: number;
  tag_no: string;
  item_name: string | null;
  aws_class: string | null;
  dia_mm: string | null;
  lot_no: string;
  /** 용해번호 칸 = 제조사 Lot(Heat) */
  heat_no: string | null;
  pjt_no: string | null;
  unit_no: string | null;
  status_name: string;
  qty: string;
  unit_cd: string;
  avail_qty: string;
  in_use_qty: string;
  /** 04 `cons_available`: 지금 불출할 수 있는가와 막는 사유 */
  ok: boolean;
  reasons: string[];
  dry_required: boolean;
  dry_text: string;
  redry_count: number;
  exposure_hours: string | null;
}

export interface ConsWelder { worker_seq: number; stamp_no: string; worker_name: string }
export interface ConsWo { wo_seq: number; erp_wo_no: string; item_name: string | null; pjt_no: string | null; unit_no: string | null; status_name: string }

export interface ConsIssue {
  issue_seq: number;
  tag_no: string | null;
  aws_class: string | null;
  lot_no: string | null;
  stamp_no: string | null;
  worker_name: string | null;
  erp_wo_no: string | null;
  qty_issued: string;
  unit_cd: string;
  issued_at: string;
  container_no: string | null;
  limit_at: string | null;
  /** 한도까지 남은 분(열린 불출만). 0이면 한도를 넘었다 */
  limit_min: number | null;
  qty_returned: string;
  qty_scrapped: string;
  status_name: string;
  self_issue: boolean;
  dry_required: boolean;
}

export const getTag = (code: string) => popGet<ConsTag>(`/wd/cons/tag${popQs({ code })}`);
export const getOptions = () => popGet<{ welders: ConsWelder[]; work_orders: ConsWo[] }>("/wd/cons/options");
export const getIssues = (open: boolean) => popGet<{ rows: ConsIssue[]; day: string }>(`/wd/cons/issues${popQs({ open: open ? "true" : "" })}`).then((r) => r.rows);
export const postIssue = (b: { tag_seq: number; worker_seq: number; wo_seq: number; qty: string; container_no?: string }) =>
  popPost<{ issue: ConsIssue; message: string }>("/wd/cons/issues", b);
export const postReturn = (issueSeq: number, b: { qty_returned: string; qty_scrapped?: string; redry_needed?: boolean; remark?: string }) =>
  popPost<{ issue: ConsIssue; message: string }>(`/wd/cons/issues/${issueSeq}/return`, b);
export const postScrap = (issueSeq: number, b: { qty_scrapped?: string; reason: string }) =>
  popPost<{ issue: ConsIssue; message: string }>(`/wd/cons/issues/${issueSeq}/scrap`, b);
export const postDry = (b: { tag_seq: number; act_kind: string; oven_no: string; temp_c: string; hours?: string; oven_gauge_no?: string }) =>
  popPost<{ dry_seq: number; warnings: string[]; message: string; tag: ConsTag }>("/wd/cons/dry", b);

export const errMsg = (e: unknown, fallback = "처리하지 못했습니다.") => (e instanceof PopApiError ? e.message : fallback);
