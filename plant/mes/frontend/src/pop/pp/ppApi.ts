// 03 POP 실적 API 호출과 응답 모양 (백엔드-약속.md 4절). 주소는 `/api/v1/pop/pp`·`/api/v1/pop/mt` 아래다.
// 수량·공수는 문자열, 시각은 `YYYY-MM-DDTHH:MM:SS`다. 오류 본문은 `{code, message, detail}`이고 `detail`은 PopApiError.extra.detail에 든다.
import { PopApiError, popGet, popPost, popQs } from "../api";

// ---------------------------------------------------------------- 응답 모양

export interface Btn { enabled: boolean; reason: string | null; confirm?: string | null }

export interface WorkerCell { worker_seq: number; name: string; role_name: string | null; is_rep: boolean; from_at: string | null }

/** ④ 열린 작업 카드 = `selected.result` = `head.my_open[]` */
export interface OpenCard {
  result_seq: number;
  result_no: string;
  wo_seq: number;
  erp_wo_no: string;
  wo_tail: string;
  start_at: string;
  elapsed_min: number;
  worker_cnt: number;
  rep_worker_seq: number | null;
  rep_name: string | null;
  others: number;
  term_seq: number | null;
  term_no: string | null;
  paused: boolean;
  stop_seq: number | null;
  stop_reason_name: string | null;
  paused_min: number | null;
  mine: boolean;
  shift_kind_name: string | null;
  is_overtime: boolean;
  workers: WorkerCell[];
}

export interface PanelProgress { done: number; total: number | null; label: string }
export interface PanelSelection { targets?: Record<string, unknown>[]; insp_seq?: number | null }
/** 패널이 틀에 돌려주는 상태(03 5.2절) + 틀이 막았으면 `frame_block` */
export interface PanelState {
  can_save: boolean;
  can_proc_done: boolean;
  block_codes: string[];
  messages: string[];
  progress: PanelProgress | null;
  pending_input: boolean;
  selection: PanelSelection | null;
  frame_block?: string | null;
}
export interface PanelItem {
  slot_name: "작업조건" | "품질검사" | string;
  panel_cd: string;
  owner_doc: string;
  registered: boolean;
  state: PanelState | null;
  notice: string | null;
}

export interface WoView {
  wo_seq: number;
  erp_wo_no: string;
  status: string | null;
  status_name: string;
  is_stopped: boolean;
  plan_start: string | null;
  plan_end: string | null;
  late_name: string | null;
  late_days: number | null;
  item_no: string | null;
  spec: string | null;
  drawing_no: string | null;
  item_group: string | null;
  route_name: string | null;
  disp_name: string | null;
  remark_text: string | null;
  proc_cd: string | null;
  proc_name: string | null;
  wo_qty: string;
  unit_cd: string | null;
  start_ok: boolean;
  start_code: string | null;
  start_message: string | null;
  start_warn: string | null;
  hold_wait: boolean;
  hold_message: string | null;
  is_rework: boolean;
  ncr_no: string | null;
  erp_plan_no: string | null;
  plan_seq: number | null;
  lot_no: string | null;
  lot_pending: boolean;
  [k: string]: unknown;
}

export interface CallRow {
  call_seq: number;
  called_at: string;
  crew_seq: number;
  crew_cd: string | null;
  term_seq: number;
  term_no: string | null;
  call_kind_name: string;
  call_reason_name: string;
  memo: string | null;
  called_by_name: string | null;
  wo_seq: number | null;
  erp_wo_no: string | null;
  result_seq: number | null;
  result_no: string | null;
  status_name: string;
  recv_name: string | null;
  recv_at: string | null;
  recv_min: number | null;
  done_at: string | null;
  action_note: string | null;
  escalated_at: string | null;
  elapsed_min: number | null;
}

export interface SelectedView {
  wo: WoView;
  qty: { plan_qty: string; good_qty: string; bad_qty: string; progress_pct: number; panel_progress: PanelProgress | null };
  result: OpenCard | null;
  buttons: Record<"start" | "close" | "start_cancel" | "stop" | "resume" | "proc_done" | "input" | "ncr" | "std_doc" | "select", Btn>;
  ncr_ctx: Record<string, unknown>;
  std_docs: { rev_seq: number; doc_no: string | null; title: string | null; rev_no: string | null; url: string | null }[];
  panels: PanelItem[];
}

export interface MainResp {
  head: {
    plant: { plant_seq: number; plant_cd: string | null; name: string } | null;
    crew_cd: string | null;
    term_no: string | null;
    today: string;
    weekday: string;
    now: string;
    worker: { worker_seq: number; emp_no: string; name: string; funcs: string[]; is_leader: boolean } | null;
    notice: { unread: number; latest: string | null };
    calls: CallRow[];
    call_blink: boolean;
    answer_count: number;
    my_open: OpenCard[];
    can_lot_trace: boolean;
  };
  crew: { crew_seq: number; crew_cd: string; name: string; input_kind_name: string | null; output_kind_name: string | null; wc_cd: string | null; wc_name: string | null; leader_name: string | null } | null;
  shift: { kind: string; label: string; start_time: string | null; end_time: string | null; elapsed_min: number; on_break: boolean; break_label: string | null; pattern: string | null; work_date: string };
  workers: { target: "result" | "ready"; result_seq: number | null; rep_name: string | null; count: number; others: number; rows: WorkerCell[] };
  open_cards: OpenCard[];
  selected: SelectedView | null;
  tabs: { results: { open_count: number }; inputs: { count: number }; history: { today_events: number } };
  refresh_sec: number;
}

export interface WoListRow {
  wo_seq: number;
  erp_wo_no: string;
  status_name: string;
  is_stopped?: boolean;
  start_ok: boolean;
  start_code: string | null;
  start_message: string | null;
  start_warn: string | null;
  item_no: string | null;
  item_name?: string | null;
  disp_name: string | null;
  route_name: string | null;
  proc_cd?: string | null;
  proc_name?: string | null;
  plan_start: string | null;
  plan_end: string | null;
  late_name: string | null;
  late_days: number | null;
  hold_wait: boolean;
  is_rework: boolean;
  ncr_no: string | null;
  wo_qty: string;
  unit_cd: string | null;
  plan_shift_name?: string | null;
  sort_no?: number | null;
  lot_no: string | null;
  lot_pending: boolean;
  open_count: number;
  assignee_rep: string | null;
  assignee_others: number;
  gray: boolean;
  [k: string]: unknown;
}

export interface ResultRow {
  result_seq: number;
  result_no: string;
  work_date: string;
  wo_seq: number;
  erp_wo_no: string;
  status_name: string;
  close_kind_name: string | null;
  proc_cd: string | null;
  proc_name: string | null;
  shift_kind_name: string | null;
  start_at: string;
  end_at: string | null;
  work_min: number | null;
  break_min: number | null;
  stop_min: number | null;
  worked_break: boolean;
  worker_cnt: number;
  labor_hr: string | null;
  rep_worker_seq: number | null;
  rep_name: string | null;
  prod_qty: string | null;
  good_qty: string | null;
  bad_qty: string | null;
  defect_type_cd: string | null;
  defect_type_name: string | null;
  is_proc_done: boolean;
  lot_no: string | null;
  confirmed_by: number | null;
  confirmed_by_name: string | null;
  confirmed_at: string | null;
  seq_no: number | null;
  send_state_name: string | null;
  term_no: string | null;
  src_kind: string | null;
  remark: string | null;
  cancel_reason: string | null;
  auto_or_force: boolean;
  [k: string]: unknown;
}

export interface EventRow {
  row_kind: "사건";
  event_seq: number;
  occurred_at: string;
  event_kind_name: string;
  wo_seq: number | null;
  erp_wo_no: string | null;
  result_seq: number | null;
  result_no: string | null;
  good_qty: string | null;
  bad_qty: string | null;
  detail: string | null;
  worker_name: string | null;
  term_no: string | null;
  src_kind: string | null;
}

export interface WorkerRow {
  serl: number;
  worker_seq: number;
  emp_no: string;
  worker_name: string;
  role: string | null;
  role_name: string | null;
  is_rep: boolean;
  other_crew: boolean;
  from_at: string;
  to_at: string | null;
  break_min: number | null;
  stop_min: number | null;
  work_min: number | null;
  labor_hr: string | null;
  leave_reason: string | null;
  /** 용접사만(04): 스탬프와 프로세스별 자격 상태 */
  stamp_no?: string;
  quals?: WelderQual[];
}

/** 용접사의 프로세스별 자격 상태(`state_name`: 유효·만료임박·만료·취소·자격없음) */
export interface WelderQual { process: string | null; state_name: string; expire_date: string | null }

export interface Candidate {
  source: "배정" | "명단";
  worker_seq: number;
  emp_no: string;
  worker_name: string;
  role_name: string | null;
  check_result_name: string | null;
  stamp_no?: string;
  quals?: WelderQual[];
  busy: { result_seq: number; result_no: string; term_no: string | null; wo_seq: number }[];
}

export interface StopRow {
  stop_seq: number;
  stop_reason?: string | null;
  stop_reason_name: string;
  memo: string | null;
  from_at: string;
  to_at: string | null;
  stop_min: number | null;
  end_kind: string | null;
  started_by_name: string | null;
  ended_by_name: string | null;
}

export interface ResultDetail extends ResultRow {
  workers: WorkerRow[];
  stops: StopRow[];
  linked_count: number;
  linked: { panel_cd: string; count: number; label: string }[];
  input_count: number;
  outbox: { if_no: string; if_key: string; seq_no: number | null; state_name: string; try_count: number; last_error: string | null; done_at: string | null }[];
  hist: { seq_no: number; act_name: string; before_json: unknown; after_json: unknown; reason: string | null; src_kind: string | null; worker_name: string | null; confirm_worker_name: string | null; occurred_at: string }[];
}

export interface ProcDoneCheck {
  ok: boolean;
  reasons: string[];
  codes: string[];
  warnings: string[];
  good_qty: string | null;
  panels: { panel_cd: string; slot_name: string; can_proc_done: boolean; messages: string[] }[];
  weld: { done: boolean; welded: number; total: number; pending_joints: unknown[]; message: string | null } | null;
  calc: {
    start_at: string;
    end_at: string;
    break_min: number;
    stop_min: number;
    work_min: number;
    worker_cnt: number;
    labor_hr: string;
    persons: { worker_seq: number; worker_name: string; work_min: number; labor_hr: string }[];
    lot_no: string | null;
    output_kind_name: string | null;
    worked_break: boolean;
    close_back_min: number;
  } | null;
}

export interface StartResp { result_seq: number; result_no: string; existing: boolean; warnings: string[]; lot_no: string | null; result: OpenCard }

export interface CallsResp {
  mine: CallRow[];
  answer: CallRow[];
  kinds: { code: string; name: string }[];
  reasons: { code: string; name: string; call_kind: string | null; call_kind_name: string | null }[];
}

export interface InputTarget { result_seq: number; result_no: string; start_at: string; end_at?: string | null; status_name?: string; paused?: boolean; default?: boolean; [k: string]: unknown }
export interface InputCandidate {
  kind: "식별표" | "피스" | "생산Lot";
  issue_seq: number;
  out_date: string;
  erp_out_no: string;
  erp_out_serl: number;
  item_no: string | null;
  item_name: string | null;
  spec: string | null;
  lot_no: string | null;
  heat_no: string | null;
  unit_cd: string | null;
  tag_seq?: number | null;
  tag_no?: string | null;
  piece_seq?: number | null;
  piece_no?: string | null;
  length_mm?: number | null;
  is_remnant?: boolean;
  prod_lot_seq?: number | null;
  prod_lot_no?: string | null;
  remain_qty: string;
  status_name: string;
  can_input: boolean;
  block_code: string | null;
  block_message: string | null;
}
export interface InputRow {
  input_seq: number;
  result_seq: number;
  result_no: string;
  wo_seq: number;
  input_kind_name: string;
  piece_no: string | null;
  tag_no: string | null;
  prod_lot_no: string | null;
  mill_cert_no: string | null;
  item_no: string | null;
  item_name: string | null;
  spec: string | null;
  lot_no: string | null;
  heat_no: string | null;
  qty: string;
  unit_cd: string | null;
  input_by_name: string | null;
  input_at: string;
  status_name: string;
  other_wo: boolean;
  send_state_name: string | null;
  cancel_reason: string | null;
}
export interface InputsResp { wo_seq: number; open_result: { result_seq: number; result_no: string; start_at: string; paused: boolean; stop_seq: number | null } | null; targets: InputTarget[]; candidates: InputCandidate[]; inputs: InputRow[] }
export interface InputScan {
  kind: "식별표" | "피스" | "생산Lot";
  seq: number;
  no: string;
  src: { tag_seq?: number; piece_seq?: number; prod_lot_seq?: number };
  can_input: boolean;
  block_code: string | null;
  block_message: string | null;
  confirmable?: boolean;
}

export interface PieceRow {
  piece_seq: number;
  piece_no: string;
  qty: string;
  length_mm: number | null;
  is_remnant: boolean;
  status_name: string;
  transfer_mark?: string | null;
  [k: string]: unknown;
}
export interface CutRow {
  cut_seq: number;
  cut_at: string;
  src_kind: string;
  tag_no: string | null;
  src_piece_no: string | null;
  stock_length_mm: number | null;
  consumed_qty: string;
  kerf_mm: number | null;
  loss_qty: string;
  result_seq: number;
  cut_by: string | null;
  canceled: boolean;
  remark: string | null;
  pieces: PieceRow[];
}
export interface CutsResp { wo_seq: number; open_result: { result_seq: number; result_no: string; paused?: boolean } | null; kerf_mm_default: number; cuts: CutRow[] }
export interface CutPieceBody { length_mm?: number; qty?: string; dims_text?: string; transfer_method: string; transfer_mark?: string; location?: string; input_now?: boolean }
export interface CutBody {
  wo_seq: number;
  src: { tag_seq?: number; piece_seq?: number };
  pieces: CutPieceBody[];
  stock_length_mm?: number;
  use_qty?: string;
  loss_qty?: string;
  kerf_mm?: number;
  remnant?: { transfer_method?: string; transfer_mark?: string; location?: string };
  remark?: string;
}
export interface CutPreview { consumed_qty: string; kerf_mm: number | null; loss_qty: string; remnant: { length_mm: number; qty: string } | null; remain_qty: string }
export interface CutSaved { cut_seq: number; consumed_qty: string; kerf_mm: number | null; loss_qty: string; pieces: PieceRow[]; remnant_length_mm: number | null; tag_remain_qty: string | null; inputs: { piece_no: string; input_seq: number | null; code: string | null; message: string | null }[] }

export interface ForemanResp { ok: boolean; worker_seq?: number; reason?: string; confirm_token?: string; expires_at?: string }

// ---------------------------------------------------------------- 오류

/** 오류 본문의 `detail` (없으면 빈 객체) */
export function errDetail(e: unknown): Record<string, unknown> {
  if (e instanceof PopApiError) {
    const d = e.extra.detail;
    if (d && typeof d === "object") return d as Record<string, unknown>;
  }
  return {};
}
export const errCode = (e: unknown) => (e instanceof PopApiError ? e.code : "");
export const errMsg = (e: unknown, fallback = "처리하지 못했습니다.") => (e instanceof PopApiError ? e.message : fallback);

// ---------------------------------------------------------------- 호출

const P = "/pp";
const M = "/mt";

/** `poll`: 타이머의 주기적 읽기면 true(서버가 무입력 시각을 갱신하지 않는다). 처리 뒤의 다시 읽기는 false. */
export const getMain = (wo?: number | null, poll = false) => popGet<MainResp>(`${P}/main${popQs({ wo })}`, { poll });
/** `GET codes?major=` 한 줄 — 사용 중인 소분류. `attrs`는 추가 열(`{열 이름: 값}`, 코드형 열은 이름으로) */
export interface CodeRow { code: string; name: string; sort_order: number; attrs?: Record<string, string> }
export const getCodes = (major: string) => popGet<{ major: string; rows: CodeRow[] }>(`${P}/codes${popQs({ major })}`);
/** `GET defect-types?proc=` 한 줄 — ERP 불량유형. `near_proc`: 그 공정의 검사항목에 걸린 것(앞에 온다) */
export interface DefectTypeRow { defect_type_cd: string; defect_type_name: string; insp_item_seq: number | null; near_proc: boolean }
export const getDefectTypes = (proc?: string | null) => popGet<{ proc: string | null; rows: DefectTypeRow[] }>(`${P}/defect-types${popQs({ proc })}`);
export const getWorkOrders = (startable: boolean) => popGet<{ crew_seq: number; today: string; rows: WoListRow[] }>(`${P}/work-orders${popQs({ startable: startable ? "true" : "" })}`);
export const selectWo = (woSeq: number | null) => popPost<{ wo_seq: number | null; erp_wo_no?: string }>(`${P}/select`, { wo_seq: woSeq });

export interface StartBody {
  wo_seq: number;
  workers?: { worker_seq?: number; emp_no?: string; role?: string }[];
  rep_worker_seq?: number;
  prod_lot_seq?: number;
  confirm_overtime?: boolean;
  confirm_move?: boolean;
}
export const startResult = (body: StartBody) => popPost<StartResp>(`${P}/results/start`, body);
export const procDoneCheck = (p: { wo: number; result?: number; good_qty?: string; bad_qty?: string; defect_type_cd?: string }) =>
  popGet<ProcDoneCheck>(`${P}/proc-done-check${popQs(p)}`);
export interface CloseBody { end_at?: string; is_proc_done?: boolean; good_qty?: string; bad_qty?: string; defect_type_cd?: string; worked_break?: boolean; remark?: string }
export const closeResult = (id: number, body: CloseBody) => popPost<{ result_seq: number; result_no: string; seq_no: number; warnings: string[]; result: ResultRow }>(`${P}/results/${id}/close`, body);
export const startCancel = (id: number, body: { reason?: string; confirm_token?: string }) => popPost<{ result_seq: number; result_no: string; warnings: string[] }>(`${P}/results/${id}/start-cancel`, body);
export const getResult = (id: number) => popGet<ResultDetail>(`${P}/results/${id}`);

export interface EditBody {
  reason: string;
  start_at?: string;
  end_at?: string;
  worked_break?: boolean;
  workers?: { worker_seq?: number; emp_no?: string; role?: string; from_at?: string; to_at?: string | null; is_rep?: boolean; leave_reason?: string }[];
  stops?: { stop_reason: string; from_at: string; to_at: string | null; memo?: string }[];
  good_qty?: string;
  bad_qty?: string;
  defect_type_cd?: string;
  is_proc_done?: boolean;
  remark?: string;
  confirm_token?: string;
}
export const editResult = (id: number, body: EditBody) => popPost<{ result_seq: number; result_no: string; seq_no: number; warnings: string[]; result: ResultRow }>(`${P}/results/${id}/edit`, body);
export const cancelResult = (id: number, body: { reason: string; confirm_token?: string }) => popPost<{ result_seq: number; result_no: string; warnings: string[] }>(`${P}/results/${id}/cancel`, body);
export const confirmResults = (id: number, resultSeqs: number[]) => popPost<{ count: number; result_nos: string[] }>(`${P}/results/${id}/confirm`, { result_seqs: resultSeqs });

export const getHistory = (scope: "wo" | "crew" | "mine", wo?: number | null, poll = false) =>
  popGet<{ scope: string; work_date: string; can_confirm: boolean; results: ResultRow[]; events: EventRow[] }>(`${P}/history${popQs({ scope, wo })}`, { poll });

export const getWorkerCandidates = (wo: number) => popGet<{ wo_seq: number; candidates: Candidate[] }>(`${P}/worker-candidates${popQs({ wo })}`);
export const getResultWorkers = (id: number) => popGet<{ result_seq: number; result_no: string; status_name: string; rows: WorkerRow[]; candidates: Candidate[] }>(`${P}/results/${id}/workers`);
export const workerAction = (id: number, body: { action: "add" | "remove" | "rep"; worker_seq?: number; emp_no?: string; role?: string; reason?: string; confirm_move?: boolean }) =>
  popPost<{ rows: WorkerRow[] }>(`${P}/results/${id}/workers`, body);

export const stopStart = (id: number, body: { stop_reason: string; memo?: string }) =>
  popPost<{ stop_seq: number; result_seq: number; from_at: string; stop_reason_name: string; suggest_call_kind: string | null }>(`${P}/results/${id}/stops`, body);
export const stopEnd = (stopSeq: number) => popPost<{ stop_seq: number; result_seq: number; to_at: string; stop_min: number }>(`${P}/stops/${stopSeq}/end`);

export const getCalls = () => popGet<CallsResp>(`${P}/calls`);
export const createCall = (body: { call_kind: string; call_reason: string; memo?: string; wo_seq?: number | null }) => popPost<CallRow & { existing?: boolean }>(`${P}/calls`, body);
export const receiveCall = (id: number) => popPost<CallRow>(`${P}/calls/${id}/receive`);
export const doneCall = (id: number, note: string) => popPost<CallRow>(`${P}/calls/${id}/done`, { action_note: note });
export const cancelCall = (id: number) => popPost<CallRow>(`${P}/calls/${id}/cancel`);

export const getInputs = (wo: number, poll = false) => popGet<InputsResp>(`${M}/inputs${popQs({ wo })}`, { poll });
export const scanInput = (wo: number, code: string) => popGet<InputScan>(`${M}/inputs/scan${popQs({ wo, code })}`);
export const addInput = (body: { wo_seq: number; result_seq?: number; src?: InputScan["src"]; code?: string; qty?: string; confirm_other_wo?: boolean }) =>
  popPost<{ input_seq: number; input: InputRow }>(`${M}/inputs`, body);
export const cancelInput = (id: number, body: { reason: string; confirm_token?: string }) => popPost<{ input_seq: number; status_name: string; seq_no: number | null }>(`${M}/inputs/${id}/cancel`, body);

export const getCuts = (wo: number, poll = false) => popGet<CutsResp>(`${M}/cuts${popQs({ wo })}`, { poll });
export const previewCut = (body: CutBody) => popPost<CutPreview>(`${M}/cuts/preview`, body);
export const saveCut = (body: CutBody) => popPost<CutSaved>(`${M}/cuts`, body);
export const verifyPiece = (pieceSeq: number, body: { confirm_token?: string }) => popPost<{ piece_seq: number; piece_no: string; status_name: string; verified_by: string | null }>(`${M}/pieces/${pieceSeq}/transfer-verify`, body);
export const cancelCut = (id: number, body: { reason: string; confirm_token?: string }) => popPost<{ cut_seq: number; pieces: PieceRow[] }>(`${M}/cuts/${id}/cancel`, body);

/** 01 `POST /auth/foreman-confirm` — 반장(또는 이기 확인자)의 사번 + PIN으로 10분짜리 토큰을 받는다 */
export const foremanConfirm = (body: { emp_no: string; pin: string; func_cd: string; ref: string }) => popPost<ForemanResp>("/auth/foreman-confirm", body);
