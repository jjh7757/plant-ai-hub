// P04-01~P04-05 용접 패널과 창이 쓰는 POP API 호출과 응답 모양 (백엔드-약속.md 6절, 04 9.2절 `/api/v1/pop/wd/…`).
// 값의 모양은 4절과 같다(시각 `YYYY-MM-DDTHH:MM:SS`, 치수·전류는 문자열 10진, 온도는 정수). 오류 본문은 `{code, message, detail}`.
import { popGet, popPost, popQs } from "../api";

const W = "/wd";

// ---------------------------------------------------------------- 응답 모양

export interface WeldProgress { done: number; total: number | null; label: string }
export interface WeldHead {
  wo_seq: number; erp_wo_no: string; proc_cd: string | null; is_rework: boolean;
  weldmap: { map_seq: number; status_name: string | null; confirmed_by_name: string | null; confirmed_at: string | null } | null;
  progress: WeldProgress | null;
  counts: Record<string, number>;
  rework: { ncr_nos: string[]; revs: number[]; text: string } | null;
}
export interface JointRow {
  joint_seq: number; joint_no: string; sheet_no: string | null; location: string | null; jt_abbr: string | null; wps_text: string | null;
  status: number | string | null; status_name: string; status_text: string; repair_rev: number; repair_seq: number | null; last_stamp: string | null;
  pass_count: number; open_pass: boolean; welded: boolean; next_action: string; blocked: boolean; block_reason: string | null;
}
export interface BaseMat { kind: string | null; kind_name: string | null; seq: number | null; no: string | null; heat: string | null; p_no: string | null; [k: string]: unknown }
export interface WpsInfo {
  wps_rev_seq: number | null; text: string | null; status_name: string | null; purge_required: boolean; positions: string | null; combo_no: string | null;
  filler_class: string | null; preheat_min_c: number | null; interpass_max_c: number | null; pwht_req: boolean | number | null;
  layers: { layer_kind_name: string | null; process: string | null; filler_class: string | null; filler_dia_text: string | null }[];
}
export interface NdeRow {
  nde_seq: number; repair_rev: number; insp_item_cd: string | null; extent_pct: number | string | null; stage_name: string | null;
  req_status_name: string | null; insp_no: string | null; judged_at: string | null; is_extra: boolean; [k: string]: unknown;
}
export interface PassRow {
  pass_seq: number; pass_no: number; layer_kind_name: string | null; stamp: string | null; process: string | null; tag_no: string | null;
  preheat_c: number | null; interpass_c: number | null; start_at: string | null; end_at: string | null; status_name: string | null;
  recorded_by: number | null; mine: boolean;
}
export interface FitupRow {
  fitup_seq: number; at: string | null; gap_mm: string | null; hilo_mm: string | null; bevel_deg: string | null; clean_ok: boolean | null; purge_ok: boolean | null;
  judge_name: string | null; is_refit: boolean; tack_pass_seq: number | null;
}
export interface BtnState { enabled: boolean; reason: string | null }
export interface CardButtons { fitup: BtnState; pass_start: BtnState; pass_end: BtnState; complete: BtnState; repair_prep: BtnState }
export interface RepairView {
  repair_seq: number; repair_rev: number; ncr_no: string | null; rework_wo_no?: string | null; status_name: string | null; over_limit: boolean;
  over_approval_name: string | null; exc_judge_name?: string | null; [k: string]: unknown;
}
export interface JointCard {
  joint: {
    joint_seq: number; joint_no: string; status: number | string | null; status_name: string; repair_rev: number; drawing_no: string | null; sheet_no: string | null;
    location: string | null; weld_position: string | null; od_mm: string | null; thk_mm: string | null; jt_abbr: string | null; jt_name: string | null;
    pwht_req: boolean | number | null; welded_at: string | null; fitup_at: string | null; last_insp_no: string | null; is_void: boolean;
  };
  rev: number;
  base_a: BaseMat | null; base_b: BaseMat | null;
  wps: WpsInfo;
  nde: NdeRow[]; passes: PassRow[]; fitups: FitupRow[];
  weld_seq: number | null; weld_status_name: string | null;
  repair: RepairView | null;
  buttons: CardButtons;
  selection: unknown;
}
export interface WelderQual { process: string | null; state_name: string; expire_date: string | null }
export interface WelderRow { worker_seq: number; emp_no: string | null; worker_name: string | null; stamp_no: string | null; source: string; quals: WelderQual[] }
export interface WeldState {
  can_save: boolean; can_proc_done: boolean; block_codes: string[]; messages: string[]; progress: WeldProgress | null; pending_input: boolean;
  frame_block?: string | null;
  weld_done?: { done: boolean; welded: number; total: number; pending_joints: unknown[]; message: string };
  [k: string]: unknown;
}
export interface OpenResult { result_seq: number; result_no: string; start_at: string; paused: boolean; stop_seq: number | null; [k: string]: unknown }
export interface WeldPanelView {
  head: WeldHead; filter: string; filters: string[]; joints: JointRow[]; selected: JointCard | null; welders: WelderRow[]; state: WeldState;
  open_result: OpenResult | null; refresh_sec: number;
}

export interface ScanJoint { kind: "이음"; joint_seq?: number; joint_no?: string; candidates?: { joint_seq: number; joint_no: string }[]; other_wo?: boolean }
export interface ScanBase { kind: string; seq: number; no: string; heat: string | null; item_seq: number | null; item_no: string | null; item_name: string | null; p_no: string | null; material: string | null; inputted: boolean | null }
export type ScanResult = ScanJoint | ScanBase;

export interface WpsView { wps_no: string | null; rev_no: string | number | null; file_name: string | null; mode: string; url: string | null; reason: string | null; watermark: string | null }

// 쓰기 응답
export interface CheckLine { item: string; ok: boolean; code: string | null; message: string | null }
export interface PassCheck {
  ok: boolean; block_code: string | null; message: string | null; stage: "common" | "pass"; lines: CheckLine[]; warnings: string[];
  confirm: { kind: string; message: string } | null; qual: { state: string; expire_date: string | null } | null;
  joint_no?: string; repair_rev?: number; process?: string | null; wpq_no?: string | null;
}
export interface PassStarted { pass_seq: number; weld_seq: number; pass_no: number; joint_no: string; repair_rev: number; status_name: string; qual: unknown; wpq_no: string | null; lines: CheckLine[]; warnings: string[] }
export interface FitupSaved { fitup_seq: number; joint_no: string; judge_name: string; is_refit: boolean; joint_status_name: string; tack_pass_seq: number | null; input_seqs: number[]; warnings: string[] }
export interface WeldCompleted {
  weld_seq: number; joint_no: string; repair_rev: number; vt_judge_name: string; completed: boolean; joint_status?: unknown; joint_status_name: string;
  pwht_reset?: boolean; nde: { insp_item_cd: string | null; extent_pct: number | string | null; stage_name: string | null; req_status_name: string | null }[];
  pwht_req?: boolean | number | null; warnings: string[];
}
export interface RepairDetail {
  repair_seq: number; repair_rev: number; ncr_seq: number | null; ncr_no: string | null; rework_wo_seq: number | null; rework_wo_no: string | null; status_name: string | null;
  over_limit: boolean; over_approval_name: string | null; exc_method: string | null; exc_depth_mm: string | null; exc_check: string | null; exc_judge_name: string | null;
  exc_at: string | null; joint_seq: number; joint_no: string; joint_status_name: string | null;
  wps: { wps_no: string | null; rev_no: string | number | null; combo_no: string | null; filler_class: string | null; preheat_min_c: number | null; interpass_max_c: number | null } | null;
  exc_methods: string[]; exc_checks: string[];
  ncr: { ok: boolean | null; message: string; ncr_no?: string | null; defect_text?: string | null; disposition?: string | null; consent_required?: boolean; consent_at?: string | null };
  foreman_func: string; foreman_ref: string;
  prepared?: boolean; warnings?: string[];
  [k: string]: unknown;
}

// ---------------------------------------------------------------- 요청 본문

export interface PassBody {
  wo_seq: number; joint_seq: number; layer_kind: string;
  welder_worker_seq?: number; cons_issue_seq?: number; tag_no?: string; filler_dia_mm?: string; position?: string;
  preheat_c?: number; interpass_c?: number; amp?: string; volt?: string; purge_ok?: boolean; note?: string;
  confirm_other_wo?: boolean;
}
export interface FitupBody {
  wo_seq: number; joint_seq: number; gap_mm: string; hilo_mm: string; bevel_deg?: string; clean_ok: boolean; purge_ok: boolean; judge: string; note?: string;
  base_a?: { kind: string; seq: number }; base_b?: { kind: string; seq: number };
  tack?: { welder_worker_seq?: number; cons_issue_seq?: number; preheat_c: number; confirm_other_wo?: boolean };
  confirm_input?: boolean; confirm_other_wo?: boolean;
}
export interface FileB64 { name: string; data_b64: string }
export interface CompleteBody {
  wo_seq: number; joint_seq: number; vt_judge: string; vt_checks: string[]; stamp_marked: boolean; vt_note?: string; files?: FileB64[]; confirm_no_cap?: boolean;
}
export interface ExcavationBody {
  wo_seq: number; exc_method: string; exc_depth_mm?: string; exc_check: string; exc_judge: string; confirm_token: string; files?: FileB64[];
}

// ---------------------------------------------------------------- 호출

/** `poll`: 메인이 타이머로 다시 읽혔을 때(서버가 무입력 시각을 갱신하지 않는다) */
export const getWeldPanel = (wo: number, joint?: number | null, filter?: string, poll = false) =>
  popGet<WeldPanelView>(`${W}/panel${popQs({ wo, joint, filter })}`, { poll });
export const getJointCard = (joint: number, wo: number) => popGet<JointCard>(`${W}/joints/${joint}${popQs({ wo })}`);
export const scanCode = (code: string, wo: number) => popGet<ScanResult>(`${W}/scan${popQs({ code, wo })}`);
export const getWpsView = (joint: number, wo: number) => popGet<WpsView>(`${W}/wps-view${popQs({ joint, wo })}`);

export const postFitup = (b: FitupBody) => popPost<FitupSaved>(`${W}/fitups`, b);
export const postPassCheck = (b: PassBody) => popPost<PassCheck>(`${W}/passes/check`, b);
export const postPassStart = (b: PassBody) => popPost<PassStarted>(`${W}/passes`, b);
export const postPassEnd = (passSeq: number) => popPost<{ pass_seq: number; status_name: string; end_at: string; joint_no: string }>(`${W}/passes/${passSeq}/end`);
export const postPassCancel = (passSeq: number) => popPost<{ pass_seq: number; status_name: string }>(`${W}/passes/${passSeq}/cancel`);
/** 용접 기록 키를 모르면 0 */
export const postComplete = (weldSeq: number | null, b: CompleteBody) => popPost<WeldCompleted>(`${W}/welds/${weldSeq ?? 0}/complete`, b);
export const getRepair = (repairSeq: number, wo: number) => popGet<RepairDetail>(`${W}/repairs/${repairSeq}${popQs({ wo })}`);
export const postExcavation = (repairSeq: number, b: ExcavationBody) => popPost<RepairDetail>(`${W}/repairs/${repairSeq}/excavation`, b);

/** 사진·파일을 `{name, data_b64}`로 바꾼다 */
export async function fileToB64(f: File): Promise<FileB64> {
  const buf = new Uint8Array(await f.arrayBuffer());
  let bin = "";
  const CH = 0x8000;
  for (let i = 0; i < buf.length; i += CH) bin += String.fromCharCode(...buf.subarray(i, i + CH));
  return { name: f.name, data_b64: btoa(bin) };
}
