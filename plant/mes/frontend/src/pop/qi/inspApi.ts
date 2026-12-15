// 05 POP 검사 기록 API 호출과 응답 모양 (백엔드-약속.md 7절). 주소는 `/api/v1/pop/qi`(+ 계측기 `/cl`) 아래다.
// 압력·치수는 문자열 10진, 시각은 `YYYY-MM-DDTHH:MM:SS`. 오류 본문은 `{code, message, detail}` — 화면은 `message`를 그대로 보인다.
import { popGet, popPost, popQs } from "../api";
import type { FileB64 } from "./qiApi";

const Q = "/qi";

// ---------------------------------------------------------------- 계측기 (5절 5.5)

export interface GaugeValid { valid: boolean; gauge_name: string | null; calib_date: string | null; due_date: string | null; cert_no: string | null; message: string; block: boolean }
export const getGaugeValid = (no: string, d?: string) => popGet<GaugeValid>(`/cl/gauges/${encodeURIComponent(no)}/valid${popQs({ d })}`);

// ---------------------------------------------------------------- 공통 모양

/** 확정 응답의 `open_ncr` — P05-07을 열 맥락(03 `selected.ncr_ctx`와 같은 모양) */
export interface NcrTarget { target_kind: string; joint_seq?: number; target_no: string; defect_rev?: number | null; qty: number }
export interface OpenNcr { channel: string; wo_seq: number; result_seq: number | null; worker_seq: number | null; term_seq: number | null; targets: NcrTarget[]; found_insp_seq: number | null; src: string }

/** 검사 기록 행(`insp_row`) — 쓰는 칸만 */
export interface InspRow {
  insp_seq: number; insp_no: string | null; insp_date: string | null; mode_name?: string | null; stage_name?: string | null; judge_name: string | null;
  status_name: string | null; wo_no?: string | null; proc_cd?: string | null; correct_cnt?: number;
  [k: string]: unknown;
}
export interface Confirmed extends InspRow { warnings: string[]; ncr_drafts?: unknown[]; seq_no?: number | null; open_ncr?: OpenNcr | null }

// ---------------------------------------------------------------- P05-03 자주·순회검사 (7.1절)

export interface SelfItem {
  insp_item_seq: number; insp_item_cd: string; insp_item_name: string; judge_kind: string | null; std_value: string | number | null;
  lower_limit: string | number | null; upper_limit: string | number | null; unit_name: string | null;
  result_value: string | null; item_judge: string | null; note: string | null; is_required: boolean;
}
export interface DraftItem { insp_item_seq: number; result_value: string | null; item_judge: string | null; item_judge_name: string | null; note: string | null }
export interface DraftGauge { gauge_no: string; use_role?: string | null; valid_at_use?: boolean | null }
export interface SelfDraft { insp_seq: number; insp_no: string | null; status_name: string | null; remark: string | null; items: DraftItem[]; gauges: DraftGauge[]; [k: string]: unknown }
export interface SelfForm {
  wo: { wo_seq: number; erp_wo_no: string; proc_cd: string | null; proc_name: string | null; [k: string]: unknown };
  mode: string; stage: string;
  open_result: { result_seq: number; result_no: string; paused?: boolean; [k: string]: unknown } | null;
  can_save: boolean; block_code: string | null; block_message: string | null; func_cd: string;
  items: SelfItem[];
  weld_vt: { total: number; pass: number; fail_joints: string[] } | null;
  draft: SelfDraft | null;
  worker: { worker_seq: number; emp_no: string; name: string };
}
export interface SelfBody {
  insp_seq?: number; wo_seq?: number; mode?: string; stage?: string;
  items: { insp_item_seq: number; result_value?: string; item_judge?: string; note?: string }[];
  gauges: { gauge_no: string; use_role?: string }[];
  remark?: string; files?: FileB64[];
}
export const getSelfForm = (wo: number, mode: string, stage: string) => popGet<SelfForm>(`${Q}/inspections/form${popQs({ wo, mode, stage })}`);
export const saveSelf = (b: SelfBody) => popPost<InspRow & { warnings: string[] }>(`${Q}/inspections`, b);
/** 본문이 있으면 저장한 뒤 확정한다(서버가 한 번에) */
export const confirmInsp = (id: number, b?: Partial<SelfBody> & { judge?: string }) => popPost<Confirmed>(`${Q}/inspections/${id}/confirm`, b ?? {});

// ---------------------------------------------------------------- P05-04·05 비파괴검사 (7.2절)

export interface NdeCounts { 합격?: number; 불합격?: number; 보류?: number; 면제?: number; 미판독?: number; [k: string]: number | undefined }
export interface NdeHead { wo_seq: number; erp_wo_no: string; proc_cd: string | null; proc_name: string | null; joint_range: string; judged: number; total: number; fail_cnt: number; retest_wait: number }
export interface NdeMethod { insp_item_seq: number; insp_item_cd: string; insp_item_name: string }
export interface NdeTarget {
  joint_seq: number; joint_no: string; repair_rev: number | null; insp_item_seq: number; insp_item_cd: string; extent_pct: number | string | null;
  stage: string | null; stage_name: string | null; req_status_name: string | null; welded_at: string | null; [k: string]: unknown;
}
export interface NdeBatchRow {
  insp_seq: number; insp_no: string | null; status_name: string | null; method_cd: string | null; joint_range: string | null; joint_cnt: number;
  counts: NdeCounts; reader_name: string | null; reader_level_name: string | null; judge_name: string | null; insp_date: string | null;
  media_kind_name: string | null; gauge_no: string | null;
}
export interface NdeJointRow {
  joint_seq: number; joint_no: string; repair_rev: number | null; rev_text: string | null; stage: string | null; stage_name: string | null;
  media_no: string | null; media_cnt: number | null; shot_at: string | null; shot_by_name: string | null; files: number | null;
  judge: string | null; judge_name: string | null; defect_type_seq: number | null; defect_type_name: string | null;
  ind_location: string | null; ind_size_mm: string | number | null; ind_cnt: number | null; read_by_name: string | null; read_at: string | null;
  j04_result: string | null; note: string | null;
  // AI 선판독(AI 09 5.2절): 참고 값이다. 판정 칸과 섞지 않는다. 영상이 없으면 ai_text는 null, ai_rank는 1
  ai_status?: string | null; ai_text?: string | null; ai_rank?: number; ai_cnt?: number;
}
export interface NdeBatchHead extends InspRow {
  method_cd: string | null; method_name: string | null; std_text: string | null; technique: string | null; media_kind_name: string | null; extent_pct: number | string | null;
  reader_name: string | null; reader_level_name: string | null; gauge_no: string | null; gauge_valid: boolean | null; gauge_due: string | null;
  joint_range: string | null; counts: NdeCounts; joint_cnt: number;
}
export interface NdeBatch { head: NdeBatchHead; joints: NdeJointRow[]; warnings?: string[] }
export interface PanelStateBase {
  can_save: boolean; can_proc_done: boolean; block_codes: string[]; messages: string[];
  progress: { done: number; total: number | null; label: string } | null; pending_input: boolean;
  selection: { targets?: NcrTarget[]; insp_seq?: number | null } | null;
}
export interface Btn { enabled: boolean; reason?: string | null; program_id?: string }
export interface NdeView {
  head: NdeHead; methods: NdeMethod[]; targets: NdeTarget[]; batches: NdeBatchRow[]; batch: NdeBatch | null; state: PanelStateBase;
  ncr_ctx: OpenNcr | null; open_result: { result_seq: number; paused?: boolean; [k: string]: unknown } | null;
  std_docs: { rev_seq: number; doc_no: string | null; title: string | null; rev_no: string | null; url: string | null }[];
  refresh_sec: number;
  buttons: { std_doc: Btn; new_batch: Btn; shoot: Btn; read: Btn; confirm: Btn; ncr: Btn };
}
export interface BatchBody {
  wo_seq: number; insp_item_seq: number; joints?: { joint_seq: number; repair_rev?: number | null }[]; all?: boolean;
  std_text?: string; technique?: string; gauge_no?: string; media_kind?: string; extent_pct?: number;
}
export interface ShotRow { joint_seq: number; repair_rev?: number | null; media_no: string; media_cnt?: number; shot_at?: string; files?: FileB64[] }
export interface ReadRow {
  joint_seq: number; repair_rev?: number | null; judge: string; defect_type_cd?: string; defect_type_seq?: number; ind_location?: string; ind_size_mm?: string; ind_cnt?: number; note?: string;
}
/** 영상 하나의 AI 선판독. 흔적 상자 좌표는 원본 영상 화소(img_w·img_h가 원본 크기). 무작위 확인에 뽑혔는지는 서버가 알려 주지 않는다 */
export interface AiMark { x: number; y: number; w: number; h: number; score: number | null; kind: string | null; kind_cd?: string | null }
export interface AiImage {
  ai_seq: number; serl: number; file_name: string | null; status: string | null; reason: string | null; film_score: number | null; marks: AiMark[];
  img_w: number | null; img_h: number | null; model_cd: string | null; threshold_cd: string | null; read_at: string | null; first_view: boolean;
}
export interface JointView {
  joint: { joint_seq: number; joint_no: string; [k: string]: unknown };
  row: NdeJointRow;
  ai?: AiImage[];
  images: { serl: number; file_name: string; url: string }[];
  prev: { insp_no: string | null; repair_rev: number | null; judge_name: string | null; media_no: string | null; attach_group_seq: number | null }[];
  reader: { ok: boolean; level_name: string | null; cert_no: string | null; valid_to: string | null; eye_next_date: string | null; message: string | null } | null;
  batch: { insp_seq: number; insp_no: string | null; method_cd: string | null };
}

export const getNde = (wo: number, batch?: number | null, joints?: number[], poll = false) =>
  popGet<NdeView>(`${Q}/nde${popQs({ wo, batch, joints: joints && joints.length ? joints.join(",") : undefined })}`, { poll });
export const createBatch = (b: BatchBody) => popPost<NdeBatch>(`${Q}/nde/batches`, b);
export const getBatch = (id: number) => popGet<NdeBatch>(`${Q}/nde/batches/${id}`);
export const saveShots = (id: number, rows: ShotRow[]) => popPost<NdeBatch>(`${Q}/nde/batches/${id}/shots`, { rows });
export const saveReads = (id: number, rows: ReadRow[]) => popPost<NdeBatch>(`${Q}/nde/batches/${id}/reads`, { rows });
export const confirmBatch = (id: number) => popPost<Confirmed>(`${Q}/nde/batches/${id}/confirm`, {});
/** 다른 영상을 열었다(zoom 없음) / 확대 보기를 열었다(zoom: true). 서버는 `{ok}`만 돌려준다 */
export const markAiSeen = (aiSeq: number, zoom = false) => popPost<{ ok: boolean }>(`${Q}/nde/ai/${aiSeq}/seen`, zoom ? { zoom: true } : {});
export const getJointView = (joint: number, batch: number) => popGet<JointView>(`${Q}/nde/joints/${joint}${popQs({ batch })}`);

// ---------------------------------------------------------------- P05-06 수압시험 (7.3절)

export interface HydroStep { step_no: number; at: string | null; pressure_mpa: string | null; gauge1_mpa: string | null; gauge2_mpa: string | null; note: string | null }
export interface HydroGauge {
  gauge_no: string; use_role: string | null; valid_at_use: boolean | null; due_date_at_use: string | null; range_min: string | null; range_max: string | null; unit_name: string | null;
}
export interface HydroWitness { insp_seq: number; insp_no: string | null; insp_party_name: string | null; witness_kind_name: string | null; status_name: string | null; judge_name: string | null; insp_date: string | null }
export interface HydroRecord {
  head: InspRow & {
    mawp_mpa: string | null; factor: string | null; test_mpa: string | null; test_mpa_reason: string | null; medium: string | null; water_temp_c: number | null;
    hold_from: string | null; hold_to: string | null; hold_min: number | null; drop_mpa: string | null; visual_ok: boolean | null; leak_yn: boolean | null;
    leak_location: string | null; gauge_ratio_pct: string | number | null; min_hold: number | null; prod_lot_no?: string | null; remark?: string | null;
  };
  steps: HydroStep[]; gauges: HydroGauge[]; witness: HydroWitness[]; warnings?: string[];
}
export interface HydroView {
  head: {
    wo_seq: number; erp_wo_no: string; proc_cd: string | null; proc_name: string | null; item_no: string | null; item_name: string | null; unit_no: string | null;
    act: { act_seq: number; act_name: string; hydro_factor: string | null; hold_min: number | null; points: { insp_party_name: string; point_kind_name: string | null; status_name: string | null; insp_no: string | null }[] } | null;
  };
  record: HydroRecord | null;
  defaults: { factor: string; gauge_count: number; range_min_pct: string; range_max_pct: string };
  state: PanelStateBase;
  open_result: { result_seq: number; paused?: boolean; [k: string]: unknown } | null;
  buttons: Record<"save" | "step" | "hold_start" | "hold_end" | "leak" | "attach" | "confirm", Btn> & { witness: Btn & { visible: boolean } };
  refresh_sec: number;
}
export interface HydroBody {
  insp_seq?: number; wo_seq?: number; mawp_mpa: string; factor?: string; test_mpa?: string; test_mpa_reason?: string; medium: string; water_temp_c: number;
  gauges: { gauge_no: string; use_role: string }[]; remark?: string;
}
export const getHydro = (wo: number, poll = false) => popGet<HydroView>(`${Q}/hydro${popQs({ wo })}`, { poll });
export const saveHydro = (b: HydroBody) => popPost<HydroRecord>(`${Q}/hydro`, b);
export const saveStep = (id: number, b: { at?: string; pressure_mpa: string; gauge1_mpa?: string; gauge2_mpa?: string; note?: string }) => popPost<HydroRecord>(`${Q}/hydro/${id}/steps`, b);
export const saveHold = (id: number, b: { action: "start" | "end"; at?: string; drop_mpa?: string }) => popPost<HydroRecord>(`${Q}/hydro/${id}/hold`, b);
export const saveLeak = (id: number, b: { leak_yn: boolean; leak_location?: string; visual_ok?: boolean; drop_mpa?: string }) => popPost<HydroRecord>(`${Q}/hydro/${id}/leak`, b);
export const attachHydro = (id: number, files: FileB64[]) => popPost<{ attach_group_seq: number | null; count: number }>(`${Q}/hydro/${id}/attach`, { files });
export const confirmHydro = (id: number, judge?: string) => popPost<Confirmed>(`${Q}/hydro/${id}/confirm`, judge ? { judge } : {});
