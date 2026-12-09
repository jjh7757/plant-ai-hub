// 05 POP 검사 포인트·요청·입회 API 호출과 응답 모양 (백엔드-약속.md 5절). 주소는 `/api/v1/pop/qi` 아래다.
// 값의 모양은 4절과 같다(시각 `YYYY-MM-DDTHH:MM:SS`, 날짜 `YYYY-MM-DD`). 오류 본문은 `{code, message, detail}`.
import { PopApiError, popGet, popPost, popQs } from "../api";

const Q = "/qi";

// ---------------------------------------------------------------- 응답 모양

/** 포인트 구분(5502) */
export type PointKind = "H" | "W" | "SW" | "R" | "A";

export interface PointCell {
  insp_party_name: string;
  point_kind_name: string | null;
  status_name: string | null;
  insp_no: string | null;
  req_no: string | null;
  run_seq: number | null;
  done_at: string | null;
  waive_reason: string | null;
  [k: string]: unknown;
}
export interface ActRow {
  act_seq: number;
  sort_no: number;
  act_name: string;
  act_kind_name: string | null;
  insp_item_cd: string | null;
  insp_item_name: string | null;
  block_target_name: string | null;
  std_ref: string | null;
  accept_text: string | null;
  shown_for?: "before" | "after";
  wo_no?: string;
  rework_only?: boolean;
  points: PointCell[];
  [k: string]: unknown;
}
export interface HoldPoint {
  run_seq: number | null; act_no: number | null; act_name: string; point_kind_name: string | null; insp_party_name: string | null;
  wo_no: string | null; status_name: string | null; req_no: string | null;
  [k: string]: unknown;
}
export interface GridCell {
  insp_seq: number | null; insp_no: string | null; insp_date: string | null; inspector_name: string | null; judge_name: string | null;
  status_name: string | null; required: boolean; missing: boolean;
}
export interface GridRow { mode: "자주" | "순회"; cells: Record<"초물" | "중물" | "종물", GridCell> }
export interface ItemRow {
  insp_item_seq: number; insp_item_cd: string; insp_item_name: string; insp_party_name: string | null; witness_name: string | null;
  is_required: boolean; is_self: boolean; last: { insp_no: string; judge_name: string | null; insp_date: string | null } | null;
}
export interface StdDoc { rev_seq: number; doc_no: string | null; title: string | null; rev_no: string | null; url: string | null }
export interface BtnState { enabled: boolean; reason: string | null }
export interface PointState {
  can_save: boolean; can_proc_done: boolean; block_codes: string[]; messages: string[];
  progress: { done: number; total: number | null; label: string } | null; pending_input: boolean; can_round?: boolean;
}
export interface PointView {
  head: {
    wo_seq: number; erp_wo_no: string; proc_cd: string | null; proc_name: string | null; itp_no: string | null; itp_rev: string | number | null;
    itp_status_name: string | null; itp_ok: boolean; itp_label: string; hold: { waiting: boolean; message: string; points: HoldPoint[] };
  };
  grid: GridRow[];
  required_stages: string[];
  points: ActRow[];
  items: ItemRow[];
  std_docs: StdDoc[];
  buttons: {
    std_doc: BtnState; request: BtnState; witness: BtnState & { visible: boolean };
    self_input: { enabled: boolean; program_id: string }; round_input: { enabled: boolean; program_id: string };
  };
  requests: ReqRow[];
  state: PointState;
  open_result: { result_seq: number; result_no: string; [k: string]: unknown } | null;
  now: string;
}

export interface ReqRow {
  req_seq: number; req_no: string; wo_seq: number; wo_no: string | null; proc_cd: string | null; proc_name: string | null; item_name: string | null;
  act_seq: number; act_no: number | null; act_name: string | null; target_kind: string | null; target_text: string | null; want_at: string | null;
  status_name: string; requested_by: number; requested_by_name: string | null; requested_at: string | null; accepted_by_name: string | null;
  due_at: string | null; overdue: boolean; call_seq: number | null; note: string | null; reject_reason: string | null;
  [k: string]: unknown;
}

export interface JointOpt { joint_seq: number; joint_no: string; repair_rev: number | null; stage: string | null; stage_name: string | null }
export interface ReqAct {
  act_seq: number; sort_no: number; act_name: string; act_kind_name: string | null; wo_seq: number; wo_no: string; proc_cd: string | null;
  insp_item_seq: number | null; points: { insp_party_name: string; point_kind_name: string | null }[]; lead_h: number; next_proc: boolean;
  want_at_default: string; joints: JointOpt[];
}
export interface ReqForm {
  wo: { wo_seq: number; erp_wo_no: string; proc_cd: string | null; proc_name: string | null; item_no: string | null; item_name: string | null };
  itp_ok: boolean; acts: ReqAct[]; target_kinds: string[]; call_seq: number | null; note_default: string | null; now: string; warnings: string[];
}
export interface FileB64 { name: string; data_b64: string }
export interface ReqBody {
  wo_seq: number; act_seq: number; target_kind: string;
  joints?: { joint_seq: number; joint_no: string; repair_rev: number | null; stage: string | null }[];
  want_at: string; note?: string; call_seq?: number; files?: FileB64[];
}
export interface ReqCreated { req_seq: number; req_no: string; status_name: string; wo_seq: number; warnings: string[] }

export interface WitnessPoint { insp_party_name: string; point_kind_name: string | null; status_name: string | null; run_seq: number | null; [k: string]: unknown }
export interface WitnessSelfItem { insp_item_seq: number; insp_item_cd: string; insp_item_name: string; result_value: string | null; item_judge: string | null; item_judge_name: string | null }
export interface WitnessSelfRec { insp_seq: number; insp_no: string; status_name: string; insp_date: string | null; judge_name: string | null; items: WitnessSelfItem[] }
export interface WitnessCand { witness_seq: number; witness_name: string; cert_text: string | null }
export interface WitnessRecord { notice_seq: number; insp_party_name: string; outcome_name: string | null; outcome_at: string | null; witness_seq: number | null; insp_no: string | null; insp_status_name: string | null }
export interface WitnessAct {
  act_seq: number; sort_no: number; act_name: string; points: WitnessPoint[]; self_records: WitnessSelfRec[];
  candidates: Record<string, WitnessCand[]>; records: WitnessRecord[];
}
export interface WitnessForm { wo_seq: number; erp_wo_no: string; itp_ok: boolean; ways: string[]; acts: WitnessAct[] }
export interface WitnessBody {
  link_insp_seq: number; insp_party: string; witness_seq?: number; witness_name?: string; witness_org?: string; witness_way: string; witness_at: string;
  items: { insp_item_seq: number; item_judge: string; note?: string }[]; opinion?: string; condition?: string; files: FileB64[]; confirm?: boolean;
  notice_seq?: number;
}
export interface WitnessSaved {
  notice_seq: number; run_seq: number; run_status_name: string; insp_seq: number | null; insp_no: string | null; insp_status: string | null;
  confirmed: boolean; warnings: string[];
}

// ---------------------------------------------------------------- 호출

export const getPoint = (wo: number, poll = false) => popGet<PointView>(`${Q}/point${popQs({ wo })}`, { poll });
export const getReqForm = (wo: number, call?: number | null) => popGet<ReqForm>(`${Q}/requests/form${popQs({ wo, call })}`);
export const getRequests = (wo: number) => popGet<{ rows: ReqRow[] }>(`${Q}/requests${popQs({ wo })}`);
export const createRequest = (b: ReqBody) => popPost<ReqCreated>(`${Q}/requests`, b);
export const acceptRequest = (id: number) => popPost<{ req_seq: number; req_no: string; status_name: string; notices: number[]; overdue: number; act_name: string }>(`${Q}/requests/${id}/accept`);
export const cancelRequest = (id: number) => popPost<{ req_seq: number; req_no: string; status_name: string }>(`${Q}/requests/${id}/cancel`);
export const rejectRequest = (id: number, reason: string) => popPost<{ req_seq: number; req_no: string; status_name: string }>(`${Q}/requests/${id}/reject`, { reason });
export const getWitnessForm = (wo: number, act?: number | null) => popGet<WitnessForm>(`${Q}/witness/form${popQs({ wo, act })}`);
export const saveWitness = (b: WitnessBody) => popPost<WitnessSaved>(`${Q}/witness`, b);

// ---------------------------------------------------------------- 오류·파일

export const errMsg = (e: unknown, fallback = "처리하지 못했습니다.") => (e instanceof PopApiError ? e.message : fallback);
export const errCode = (e: unknown) => (e instanceof PopApiError ? e.code : "");

/** 사진·파일을 `{name, data_b64}`로 바꾼다(01 첨부 `files`) */
export async function fileToB64(f: File): Promise<FileB64> {
  const buf = new Uint8Array(await f.arrayBuffer());
  let bin = "";
  const CH = 0x8000;
  for (let i = 0; i < buf.length; i += CH) bin += String.fromCharCode(...buf.subarray(i, i + CH));
  return { name: f.name, data_b64: btoa(bin) };
}
