// 05 부적합 POP 호출과 응답 모양 (백엔드-약속 8절, 서버 `nc/pop/ncr.py`). 창 P05-07 부적합 발행이 쓴다.
import { popGet, popPost } from "../api";

export { errCode, errMsg } from "../qi/qiApi";
export { fileToB64, type FileB64 } from "../qi/qiApi";

/** 맥락의 대상 한 줄 (04 stamps 같은 다른 키는 서버가 무시한다) */
export interface NcTargetIn {
  target_kind: string;
  target_no?: string;
  joint_seq?: number;
  piece_seq?: number;
  tag_seq?: number;
  prod_lot_seq?: number;
  item_seq?: number;
  charge_seq?: number;
  defect_rev?: number | null;
  qty?: number | string;
}

/** 창을 여는 맥락 (03 `selected.ncr_ctx`·05 검사 확정 `open_ncr`와 같은 모양). 서버가 worker_seq·term_seq·channel을 바꾼다 */
export interface NcrCtx {
  channel?: string;
  wo_seq: number;
  result_seq?: number | null;
  worker_seq?: number | null;
  term_seq?: number | null;
  targets: NcTargetIn[];
  found_insp_seq?: number | null;
  src?: string;
  src_seq?: number | null;
}

export interface NcBtn { enabled: boolean; reason: string | null }

/** form의 대상 행: 서버가 확인한 값 + 이음이면 용접사 스탬프·WPS·작업지시 */
export interface NcTargetRow {
  target_kind: string;
  target_no: string | null;
  joint_seq: number | null;
  piece_seq: number | null;
  tag_seq: number | null;
  prod_lot_seq: number | null;
  item_seq: number | null;
  charge_seq: number | null;
  defect_rev: number | null;
  qty: string | number;
  jt_name: string | null;
  stamps?: string[];
  wps_no?: string | null;
  wo_no?: string | null;
}

export interface DefectType { defect_type_seq: number; defect_type_cd: string; defect_type_name: string }
export interface DefectCause { defect_cause_seq: number; defect_cause_cd: string; defect_cause_name: string }
export interface NcExisting { ncr_seq: number; ncr_no: string | null; detail_step_name: string | null; content: string | null }

export interface NcrForm {
  ctx: NcrCtx;
  wo: { wo_seq: number; erp_wo_no: string; proc_cd: string | null; proc_name: string | null };
  found_insp: { insp_seq: number; insp_no: string | null } | null;
  defect_wo: { wo_seq: number; erp_wo_no: string; proc_cd: string | null } | null;
  targets: NcTargetRow[];
  target_text: string | null;
  defect_type_seq: number | null;
  content: string;
  found_via: string;
  existing: NcExisting | null;
  defect_types: DefectType[];
  defect_causes: DefectCause[];
  via_options: string[];
  disp_options: string[];
  buttons: { draft: NcBtn; issue: NcBtn };
  error: { code: string; message: string } | null;
}

export interface NcrSaveBody {
  ctx: NcrCtx;
  act: "초안" | "발행";
  defect_type_seq?: number;
  defect_cause_cd?: string;
  content: string;
  found_via: string;
  proposed_disp?: string;
  files?: { name: string; data_b64: string }[];
}

export interface NcrSaved {
  ncr_seq: number;
  ncr_no: string | null;
  status_name?: string | null;
  detail_step_name?: string | null;
  target_text: string | null;
  existing?: boolean | unknown;
  /** existing일 때: 이번에 그 부적합에 더해진 대상 번호 */
  added?: string[];
  /** existing일 때: 이미 결정 단계에 들어가 담지 못한 대상 번호 */
  uncovered?: string[];
  message: string;
}

export interface NcrRow {
  ncr_seq: number; ncr_no: string | null; issue_date: string | null; drafted_at: string | null; status_name: string | null;
  detail_step_name: string | null; disp_kind_name: string | null; target_text: string | null; content: string | null; wo_no: string | null;
}
export interface NcrOne extends NcrRow {
  targets: { serl: number; target_kind_name: string; target_no: string; defect_rev: number | null; qty: string | number; repair_rev: number | null;
    repair_status_name: string | null; retest_insp_no: string | null; retest_judge_name: string | null }[];
}

export const getNcrForm = (ctx: NcrCtx) => popPost<NcrForm>("/nc/ncrs/form", { ctx });
export const saveNcr = (body: NcrSaveBody) => popPost<NcrSaved>("/nc/ncrs", body);
export const listNcrs = (days = 30) => popGet<{ rows: NcrRow[] }>(`/nc/ncrs?days=${days}`);
export const getNcr = (ncrSeq: number) => popGet<NcrOne>(`/nc/ncrs/${ncrSeq}`);
