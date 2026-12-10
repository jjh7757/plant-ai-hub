// 전자결재 응답의 모양(백엔드-약속.md 5.1·5.2절). 화면이 읽는 키만 적었다. 서버가 더 주는 키는 무시한다.

export interface BoxRow {
  doc_seq: number;
  doc_id: string | null;
  status: string;
  status_badge: string;
  title: string;
  form_name: string;
  doc_no: string | null;
  approver_label?: string | null;
  drafter_label?: string | null;
  dept_name?: string | null;
  at?: string | null;
  via_delegate?: boolean;
  orig_label?: string | null;
  sec_grade?: string | null;
  erp_mark?: string | null;
  origin_kind?: string | null;
  has_attach?: boolean;
  is_draft?: boolean;
  unread?: boolean;
}

export interface BoxPage {
  box: string;
  title: string;
  total: number;
  page: number;
  size: number;
  pages: number;
  sizes: number[];
  folder: { folder_seq: number; name: string } | null;
  items: BoxRow[];
}

export interface HomeResp {
  counts: Record<string, number>;
  cards: { name: string; box: string; count: number }[];
  pending: BoxRow[];
  progress: Record<string, BoxRow[]>;
  quick_forms: { form_seq: number; form_name: string }[];
  absence: { text: string } | null;
}

export interface LineCell {
  line_no: number;
  line_kind: string;
  status: string;
  head: string;
  stamp: string;
  emp_no: string;
  name: string;
  dept_name?: string | null;
  duty_name?: string | null;
  acted_at?: string | null;
  arrived_at?: string | null;
  acting?: { emp_no: string; name: string; text: string; absence_seq?: number } | null;
  delegate_pending?: { text: string; from_date?: string; to_date?: string } | null;
  coop_opinion?: string | null;
  is_current: boolean;
  skipped: boolean;
  ended: boolean;
  replaced_from_emp_no?: string | null;
}

export interface Attach {
  attach_group_seq: number;
  serl: number;
  file_name: string;
  file_size: number;
  sec_grade_name?: string | null;
  src_kind_name?: string | null;
  fetch_status?: string | null;
  created_at?: string | null;
}

export interface BodyPart {
  part_no: number;
  kind: string;
  src: string;
  items?: { key: string; label: string; value: unknown }[];
  cols?: { key: string; label: string; type: string; sum?: boolean }[];
  rows?: Record<string, unknown>[];
  total?: Record<string, number>;
  html?: string;
}
export interface Body { tpl_cd?: string; tpl_rev?: number; parts: BodyPart[] }

export interface DocComment {
  cmt_seq: number;
  writer_label: string;
  body: string | null;
  deleted_yn: boolean;
  deleted_text?: string | null;
  written_at: string;
  attachments: Attach[];
  mine: boolean;
}

export interface ErpReply {
  reply_serl: number;
  kind: string;
  slip_no?: string | null;
  acct_slip_no?: string | null;
  erp_status?: string | null;
  reason?: string | null;
  replied_at?: string | null;
  erp_user_name?: string | null;
  canceled_at?: string | null;
  canceled_by_name?: string | null;
  display?: { label: string; value: string }[];
}

export interface DocOpen {
  ok: boolean;
  doc_seq: number;
  doc_id: string;
  relation: string;
  watermark_yn: boolean;
  watermark_text: string | null;
  head: {
    form_name: string; doc_no: string | null; doc_no_label: string; title: string; status: string; badge: string | null;
    sec_grade: string; data_origin: string; doc_id: string; origin_kind: string; drafter_label: string;
    submitted_at?: string | null; ended_at?: string | null; amount?: number | null; submit_comment?: string | null; pjt_no?: string | null;
    reg?: { reg_rev?: number; reg_row_no?: number | null; line_diff_cnt?: number; retain_until?: string | null } | null;
  };
  tools: { print: boolean; history: boolean; map: boolean; copy: boolean; folder: boolean };
  buttons: string[];
  can_final_approve: boolean;
  final_approve: { ok?: boolean; band_label?: string | null; [k: string]: unknown } | null;
  acting_notice: { text: string } | null;
  lines: LineCell[];
  recv: { items: { label: string; status?: string | null; note?: string | null; confirmed_at?: string | null }[]; empty: boolean };
  viewers: { items: { label: string; emp_no?: string }[]; empty: boolean };
  opinions: { line_no: number; who: string; action: string; acted_at: string; comment?: string | null; opposed: boolean }[];
  body: Body | null;
  attachments: Attach[];
  refs: ({ viewable: true; doc_id: string; form_name: string; title: string; status: string; doc_no?: string | null } | { viewable: false; label: string; form_name: string })[];
  erp: null | {
    results: ErpReply[]; notify_text?: string | null; waiting_text?: string | null; cancel_text?: string | null; reject_reason?: string | null;
  };
  comments: DocComment[];
  row_ver: number;
  history_allowed: boolean;
  comment_defaults?: { submit: string; approve: string; final: string; coop: string };
  print: { allowed: boolean; blocked_message: string | null; seal_available: boolean };
}

export interface ActResult { doc_id: string; status: string; badge?: string | null; doc_no?: string | null; row_ver: number }

// ---------------------------------------------------------------- 결재선 (02-07)
export interface SuggestStep {
  order: number; line_kind: string; emp_no: string; label: string; dept_name?: string | null; duty_name?: string | null;
  fixed_yn?: boolean; final_auth_yn?: boolean; delegate?: { emp_no: string; label: string; from?: string; to?: string } | null;
  notes?: string[]; added_yn?: boolean; pm_yn?: boolean;
}
export interface SuggestResp {
  form_seq: number; edit_scope: string; band_label?: string | null; rule_cd?: string; reg_rev?: number; final_auth_order?: number | null;
  steps: SuggestStep[];
  receivers: { kind: string; emp_no?: string | null; dept_cd?: string | null; label: string }[];
  viewers: { emp_no: string; label: string }[];
  blocks: { code: string; message: string }[];
  warnings: { code: string; message: string }[];
  infos: { code: string; message: string }[];
}

/** 창과 작성 화면이 주고받는 결재선. 칸마다 표시용 이름을 함께 든다(서버에는 사번·구분만 보낸다). */
export interface LineStep { emp_no: string; line_kind: "결재" | "협조"; label: string; dept_name?: string | null; fixed?: boolean; tags?: string[] }
export interface LineRecv { kind: "사원" | "부서"; emp_no?: string | null; dept_cd?: string | null; label: string }
export interface LineView { emp_no: string; label: string }
export interface LineSet { steps: LineStep[]; receivers: LineRecv[]; viewers: LineView[] }

export const toLinesPayload = (l: LineSet) => ({
  approvals: l.steps.map((s, i) => ({ order: i + 1, line_kind: s.line_kind, emp_no: s.emp_no })),
  receivers: l.receivers.map((r) => (r.kind === "부서" ? { kind: "부서", dept_cd: r.dept_cd } : { kind: "사원", emp_no: r.emp_no })),
  viewers: l.viewers.map((v) => ({ emp_no: v.emp_no })),
});
