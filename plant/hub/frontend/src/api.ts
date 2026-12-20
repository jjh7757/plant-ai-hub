// AI 허브 API의 응답 모양. 주소와 권한은 plant/hub/README.md "주소"와 "화면" 절, 백엔드 `hub/modules/*/api.py`·`screen_api.py`.
// API 루트는 공용 틀의 기본값(`/api/v1`)을 그대로 쓴다(로그인 `auth/…`도 같은 루트 아래다).

export const SYSTEM_NAME = "AI 허브"; // 회사 이름이 정해지기 전의 일반 이름

export interface MenuItem { key: string; path: string; label: string; screen_id: string | null }

export interface MeResp {
  user: { user_seq: number; user_id: string; name: string; emp_no: string | null; groups: string[]; is_admin: boolean; today: string };
  groups: string[];
  menu: MenuItem[];
  home: string;
  can_approve: boolean;
  unread_notices: number;
}

export interface Notice {
  notice_seq: number; kind: string; title: string; body: Record<string, unknown> | null; to_group: string | null;
  conversation_id: number | null; agent_cd: string | null; from_emp_no: string | null; created_at: string; read_at: string | null;
}

// ---- 승인 (ap) ----
export interface Evidence {
  exists?: boolean; status?: string; status_raw?: string | null; locked_at?: string | null; fail_count?: number | null;
  pw_expires_at?: string | null; external?: boolean | null; employment?: string | null;
}

export interface ApprovalRequest {
  approval_no: string; kind: string; system: string; system_label: string; state: string; requested_at: string | null;
  expires_at: string | null; decided_at: string | null; cancel_reason: string | null; exec_at: string | null;
  exec_code: string | null; conversation_id: number | null;
  // full=True일 때만
  target_emp_no?: string; requester_emp_no?: string; requester_name?: string | null; requester_dept?: string | null;
  agent_cd?: string | null; mfa_confirmed_at?: string | null; evidence?: Evidence | null; employment?: string | null;
  agent_note?: { text: string | null; template_id: string | null }; approver_emp_no?: string | null;
  approver_mfa_at?: string | null; decision_note?: string | null; approve_check?: Record<string, unknown> | null;
  exec_started_at?: string | null; exec_http_status?: number | null; exec_result?: Record<string, unknown> | null;
  notified_at?: string | null;
}

// ---- 헬프데스크 (hd) ----
export interface TurnButton {
  label: string; kind: string; system: string; turn_id: number;
  request: { approval_no: string; state: string } | null;
}

export interface Turn {
  turn_id: number; speaker: "직원" | "에이전트" | "허브" | string; text: string; masked: boolean;
  template_id: string | null; proposal: string | null; button: TurnButton | null; created_at: string;
}

export interface Conversation { conversation_id: number; ended_at: string | null; turns: Turn[] }

export interface ConversationRow {
  conversation_id: number; agent_cd: string | null; agent_name: string | null; started_at: string; ended_at: string | null;
  end_kind: string | null; turns: number; last_at: string | null;
}

// ---- 에이전트 (ag) ----
export interface Agent {
  agent_cd: string; name: string; version: string; maker: string | null; status: string; run_mode: string;
  purpose: string | null; schedule: string | null; call_url: string | null; requested_tools: string[]; audience: string[];
  secret_issued_at: string | null;
  install: { version: string; tools: string[]; audience: string[]; installed_at: string | null } | null;
}

export interface AgentDetail extends Agent {
  description: string | null; manifest: Record<string, unknown> | null; registered_by: string | null;
  registered_at: string | null;
  install_history: { install_seq: number; version: string; tools: string[]; audience: string[]; installed_by: string | null;
    installed_at: string | null; current: boolean; ended_at: string | null }[];
}

export interface ToolInfo { tool_cd: string; description: string; need_delegation: boolean; source: string; result_grade: string | null; use_yn: boolean }

// ---- 브리핑 (bf) ----
export interface BriefSection { title?: string; lines?: unknown[]; table?: { columns?: unknown[]; rows?: unknown[][] }; model?: boolean }

export interface BriefingRow {
  briefing_seq: number; brief_date: string; run_id: string; agent_cd: string; title: string | null; model_used: boolean;
  send_result: string | null; ref_count: number; created_at: string;
}

export interface EvidenceItem {
  ref: string; available: boolean; tool_cd?: string; source_system?: string | null; section?: string | null; route?: string;
  exclude_reason?: string | null; grade?: number; grade_name?: string | null; origin?: number; origin_name?: string | null;
  suspect?: boolean; created_at?: string; expires_at?: string; value?: unknown;
}

export interface BriefingDetail {
  briefing_seq: number; brief_date: string; run_id: string; agent_cd: string; created_at: string;
  sections: BriefSection[]; shown: BriefSection[] | null; revealed_tokens: number; model_used: boolean;
  model_note: string | null; model_note_shown: string | null; recipients: string[]; send_result: string | null;
  evidence: EvidenceItem[]; shifted_days?: number;
}

// ---- 운영 자료 (op) ----
export interface BackupRun {
  run_seq: number; run_id: string; kind: string; target: string; started_at: string | null; ended_at: string | null;
  result: string; size_bytes: number | null; file_count: number | null; location: string | null;
  checks: Record<string, string> | null; rto_sec: number | null; anchor_count: number | null; message: string | null;
  manifest_hash: string | null; received_at: string | null;
}

export interface OpAlert {
  alert_seq: number; source: string; source_event_id: string; severity: string; category: string | null; title: string | null;
  detail: string | null; asset: string | null; user: string | null; occurred_at: string | null;
  metrics: Record<string, unknown> | null; grade: number; sample: boolean; received_at: string | null; suspect: boolean;
}

// ---- 경보 조사 (op/investigations, H15) ----
export interface InvestigationRow {
  inv_seq: number; run_id: string; agent_cd: string; status: string; title: string | null; top_cause: string | null; cause_text?: string | null;
  causes: { name: string; likelihood: string }[]; opened_at: string; done_at: string | null; model_used: boolean; send_result: string | null;
  verdict: string | null; verdict_note: string | null; verdict_by: string | null; verdict_at: string | null; alerts: number;
  /** 옮겨 실은 기록이면 true(AI 02 9.7절) */
  archive?: boolean;
  /** 조사 체험이면 true(AI 02 9.9절) */
  drill?: boolean;
}

/** AI에게 조사 맡겨 보기(op/drill.py). 시연 서버가 아니면 `{on: false}`뿐이다. */
export type DrillBoard = { on: false } | { on: true; per_day: number | null; left: number | null; running: number | null; model: string | null; cases: { case: string; group: string; title: string; story: string; last: number | null; live: boolean }[] };
/** live: 저장된 기록이 아니라 이 서버의 ERP를 실제로 멈춘 것 */
export interface DrillInfo { case: string; title: string; story: string | null; live: boolean; captured_at: string | null }

export interface InvestigationArchive { source: string; note: string | null; case: string; captured_at: string; loaded_at: string }

export interface InvestigationDetail extends Omit<InvestigationRow, "alerts" | "archive" | "drill"> {
  archive: InvestigationArchive | null; drill: DrillInfo | null;
  sections: BriefSection[]; shown: BriefSection[]; model_note: string | null; recipients: string[]; alerts: OpAlert[]; evidence: EvidenceItem[];
  turns: InvestTurn[]; turn_items: EvidenceItem[]; todo: TodoItem[]; path: IncidentPath;
  /** 승인된 작업이라는 결론을 허브가 목록과 맞춘 결과(AI 17). 주장이 없으면 null. 예전 허브는 보내지 않는다. */
  work_claim?: WorkClaim | null;
  /** 사고 서버의 프로세스를 시스템 구성과 견준 결과(AI 18). 허브가 저장한 결론의 값이다. 없거나 예전 허브면 null·없음. */
  program_check?: ProgramCheck | null;
  /** 지식 검색(AI 16)에서 AI가 참고한 글. 허브가 저장한 결론의 값이다. 참고한 글이 없거나 예전 허브면 빈 목록·없음. */
  references?: KbReference[];
  kb_release?: { hash: string; sources: string[] } | null;
  /** 허브가 AI의 결론 글에서 지운(이 조사에서 보여 준 적 없는) 기법 번호 수 */
  kb_ids_removed?: number;
  /** 가설과 확인 목록(AI 19). 허브가 저장한 결론의 값이다. 칸이 없거나 예전 허브면 빈 목록·없음. */
  hypotheses?: Hypothesis[];
  checklist?: CheckItem[];
  /** 채택한 가설의 확인 목록 가운데 보지 않은 항목 수 */
  check_gaps?: number;
  /** 하나도 확인하지 않고 버린 가설의 번호 */
  rejected_unchecked?: string[];
  /** 앞 경보와의 관계(AI 20). 허브가 저장한 결론의 값이다. 후보가 없거나 예전 허브면 빈 목록·없음. */
  relations?: Relation[];
  link_paths?: LinkPath[];
  /** 되물었는데도 판단 못함이고 길에 보지 않은 기록이 남았을 때만 값이 있다(허브가 머리 줄을 쓰는 조건과 같다) */
  link_gaps?: number;
}

export interface Relation { alert: number; verdict: "이어짐" | "별개" | "판단 못함"; refs: string[]; why: string; from: string | null; to: string | null; counts: HypoCounts }
/** `paths`: 길마다 서버 이름(중간에 여러 대면 `a / b`)의 순서. `items[].state`는 CheckItem과 같은 이름 */
export interface LinkPath { alert: number; from: string | null; to: string | null; paths: string[][]; items: LinkItem[] }
export interface LinkItem { host: string; record: string; tool: string | null; state: string; refs: string[]; note: string | null }

export interface HypoCounts { seen: number; empty: number; unseen: number; unseeable: number; blocked_only: number }
export interface Hypothesis {
  id: string; name: string; nature: string | null; host: string | null; card: string | null; verdict: "채택" | "버림" | "판단 못함"; why: string; link: string | null; counts: HypoCounts;
}
/** `state`: 안 봄 · 봤음 · 봤음·비어 있음 · 수집 안 함 · 차단만 · 모름 */
export interface CheckItem {
  hypothesis: string; id: string; record: string | null; tool: string | null; host: string | null; needs: string[]; state: string; refs: string[]; note: string | null;
}

/** `id`·`title`·`source`·`version`·`url`·`release`는 허브가 저장된 카드에서 붙인 값, `why`는 AI가 적은 참고한 까닭 */
export interface KbReference { id: string; title: string; source: string | null; version: string | null; url: string | null; release: string | null; why: string | null }

// ---- 프로그램 대조 (op/programs, AI 18) ----
export interface ProgramHost { host: string; state: "밖 있음" | "모두 구성에 있음" | "견줄 자료 없음"; outside: string[]; count: number }
/** `lines`는 서버마다 허브가 쓴 문장, `message`는 가능성을 낮춘 까닭(낮추지 않았으면 null). */
export interface ProgramCheck { hosts: ProgramHost[]; lowered: boolean; lines: string[]; message: string | null }

// ---- 승인된 작업 (op/works, AI 17) ----
export type WorkState = "승인대기" | "승인" | "취소" | "기간지남";
export interface WorkRow {
  work_seq: number; work_no: string; kind: string; title: string; starts_at: string; ends_at: string; hosts: string[]; state: WorkState;
  registered_by: string; registered_name: string | null; registered_at: string;
  approved_by: string | null; approved_name: string | null; approved_at: string | null;
  canceled_by: string | null; canceled_name: string | null; canceled_at: string | null;
  mine: boolean; can_approve: boolean; can_cancel: boolean;
}
export interface WorkList { works: WorkRow[]; can_edit: boolean; kinds: string[]; max_days: number; max_hosts: number }
/** 허브의 값으로 만든 확인·경고. `message`는 허브가 쓴 문장이다. */
export interface WorkClaim {
  state: "확인" | "일부만" | "미등록";
  works: { work_no: string; kind: string; title: string; starts_at: string; ends_at: string; hosts: string[] }[];
  uncovered: { alert_seq: number; title: string }[];
  message: string;
}

/** 구성 그림에 그릴 것(op/path.py). `추정`은 기록이 없는 구간이다. */
export interface PathHop { from: string; to: string[]; via?: string; state: "통과" | "차단" | "추정"; at: string; text: string; refs: string[] }
export interface IncidentPath {
  rows: { name: string; nodes: { id: string; name: string; hosts: string[] }[] }[]; outside: { id: string; name: string }[];
  marks: { id: string; level: "이상" | "주의"; text: string }[]; hops: PathHop[];
}

/** 물어볼 사람(op/contacts.toml). 목록에 없는 계정이면 이름·전화·메일이 빈다. */
export interface TodoPerson { id: string; name: string; dept: string; tel: string; email: string; ask: string; refs: string[] }
/** 확인 순서를 묶고 저장된 기록에서 답을 붙인 할 일(op/todo.py). `조회`는 답이 다 나온 것. */
export interface TodoItem {
  key: string; kind: "조회" | "사람" | "조치"; title: string; people: TodoPerson[]; facts: { label: string; text: string; refs: string[] }[]; notes: string[];
  acts: TodoAct[]; asks: { text: string; model: boolean }[]; model: boolean;
}

/** 조사 화면에서 바로 실행하는 조치(op/actions.py). 대상은 저장된 기록에서만 나온다. */
export type ActionKind = "주소차단" | "서버분리" | "계정잠금" | "서비스재시작" | "설정복구" | "로그백업" | "파일정리";
export interface TodoAct { kind: ActionKind; target: string; name: string }
export interface ActionRow {
  action_seq: number; kind: ActionKind; op: "적용" | "해제"; target: string; minutes: number | null; state: "대기" | "실행중" | "성공" | "실패";
  by: string; requested_at: string; done_at: string | null; message: string | null;
}
/** 장비의 지금 상태(IF-AI-31)와 이 조사에서 한 조치(최근 것부터). */
export interface ActionBoard {
  device: { connected: boolean; label: string; can: ActionKind[]; active: { kind: ActionKind; target: string; left_sec: number | null; hits: number }[];
    sessions: { user: string; from: string; since: string }[]; services: { name: string; up: boolean }[]; errors: string[];
    /** 되돌릴 수 있는 설정 파일이 정상본과 다른가. 예전 허브는 보내지 않는다. */
    configs?: { name: string; changed: boolean }[];
    /** 용량 조치(AI 11)용. 예전 허브는 보내지 않는다. */
    db_logs?: { name: string; used_pct: number; log_mb: number; wait: string }[];
    folders?: { name: string; old_files: number; old_mb: number; keep_days: number }[] };
  log: ActionRow[];
  /** 다른 조사에서 하루 안에 끝낸 용량 조치(대상마다 마지막 것). 예전 허브는 보내지 않는다. */
  elsewhere?: (ActionRow & { inv_seq: number })[];
}

/** 단계별 조사의 차례: 모델이 고른 조회와 결론(허브가 보관한 기록). */
export interface InvestTurn {
  turn: number; status: string; at: string; provider: string; model: string; error: string | null;
  usage: { input_tokens: number; output_tokens: number };
  calls: { tool: string | null; args: Record<string, unknown>; why: string; status: string; refs: string[]; error: string | null; count: number | null }[];
  conclusion: { cause: string; target: string; likelihood: string; summary: string; evidence_dropped: number; likelihood_lowered: boolean;
    /** 결론의 성격(AI 17). 예전 기록에는 없다. */
    nature?: string } | null;
}

export interface VerdictCount { cause: string; total: number; 맞음: number; 다름: number; 모름: number }

// ---- 모니터링 (op/monitor, H14) ----
export interface MonitorCheck {
  check_id: string; source: string; category: string | null; asset: string | null; level: string; title: string;
  since: string | null; checked_at: string | null; stale: boolean; metrics: Record<string, unknown>; suspect: boolean;
}

export interface MonitorArea { key: string; label: string; level: string; fact: string; stale: number; checks: MonitorCheck[] }

/** 시스템 구성 탭(AI 30): 점검을 구성 그림의 상자에 이은 결과. 점검이 이어지지 않은 상자는 `nodes`에 없다. */
export interface MonitorMap {
  rows: IncidentPath["rows"];
  nodes: { id: string; level: "정상" | "주의" | "이상" | "수집 끊김"; note: string; checks: string[] }[];
  loose: string[]; checks: MonitorCheck[]; every_sec: number | null;
}

/** 보안 점검 탭(AI 31): 점검과 허브 경보를 보안 묶음으로 모은 것. `level`이 "설정되지 않음"이면 그 묶음의 점검이 없거나 허브 설정이 비어 있다. */
export interface SecurityRow { kind: "check" | "alert"; id: string; level: string; title: string; at: string | null; stale?: boolean; inv_seq?: number; off?: boolean }
export interface SecurityGroup { key: string; label: string; level: string; recent_24h: number; rows: SecurityRow[] }
export interface MonitorSecurity { groups: SecurityGroup[]; absent: { label: string; why: string }[] }

export interface MonitorData {
  as_of: string;
  collector: { state: string; received_at: string | null; silent_min: number | null };
  areas: MonitorArea[]; open: (MonitorCheck & { area: string })[];
  recent: { alert_seq: number; severity: string; source: string; title: string | null; occurred_at: string | null; sample: boolean;
    recovered: boolean; suspect: boolean }[];
  hours: number;
  map?: MonitorMap;  // 예전 허브는 보내지 않는다
  security?: MonitorSecurity;  // 예전 허브는 보내지 않는다
  history: {
    start: string; end_sec: number; rows: { key: string; area: string; label: string; spans: [number, number, string][] }[];
    charts: Record<string, { bucket_sec: number; lines: { name: string; points: [number, number][] }[] }>;
  };
}

// ---- 감사 (au) ----
export interface AuditEvent {
  seq: number; at: string; actor_kind: string; actor_id: string | null; on_behalf: string | null; agent_cd: string | null;
  event: string; target: string | null; result: string; has_body: boolean;
}

export interface AuditDetail extends AuditEvent {
  args_hash: string | null; detail: unknown; prev_hash: string; row_hash: string;
  body: { purpose: string | null; created_at: string | null; body_hash: string | null } | null;
}

export interface VerifyResult {
  ok: boolean; checked: number; last_seq: number; anchors_checked: number; external_checked: number;
  problems: { seq: unknown; reason: string }[]; warnings: string[];
}

// ---- 게이트웨이 (lg) ----
export interface LgStatus extends LgStatusLocal {
  switch: { enabled: boolean; file_enabled: boolean; screen_enabled: boolean; changed_by: string | null; changed_at: string | null; reason: string | null };
  breaker: { provider: string; state: string; changed_at: string | null; open_until: string | null; stats: Record<string, unknown> | null };
  model: { provider: string; region: string; model_id: string; endpoint: string; thinking: string; max_tokens: Record<string, number>;
           demo_data_only?: boolean; cross_region?: boolean };
  calls_24h: Record<string, number>;
  agents: { agent_cd: string; purpose: string; limits: Record<string, number>; today: Record<string, number> }[];
}

// 게이트웨이 상태에 사내 모델 경로(AI 04)가 더한 칸. 백엔드 `lg/gateway.py` `status()`.
export interface LgBreaker { provider: string; state: string; changed_at: string | null; open_until: string | null; stats: Record<string, unknown> | null }

export interface LgTierCalls { total: number; ok: number; provider_fail: number; provider_error: number; refused: number }

export interface LgLocal {
  enabled: boolean; provider: string; base_url: string; model_cd: string; model_status: string | null; timeout_sec: number;
  full_text_purposes: string[]; usable: boolean; unusable_reason: string | null; thinking: string;
}

export interface LgStatusLocal {
  breakers: { external: LgBreaker; local: LgBreaker };
  local: LgLocal;
  routing: Record<string, string>;
  calls_24h_by_tier: Record<string, LgTierCalls>;
}

// ---- 사내 모델 반입 기록 (lg, 04 6.4절). 백엔드 `lg/intake.py` `model_json`, `lg/screen_api.py` ----
export interface ModelRow {
  model_cd: string; status: string; source_repo: string; source_revision: string; developer: string | null; developer_country: string | null;
  architecture: string | null; license_name: string | null; artifact_name: string | null; artifact_sha256: string | null;
  artifact_bytes: number | null; eval_result: string | null; requested_by: string; requested_at: string | null;
  decided_by: string | null; decided_at: string | null; reason: string | null;
}

export interface UpstreamFile { name: string; size: number | null; hash_kind: string; expected: string; sha256: string | null; git_sha1?: string; ok: boolean }

export interface EvalTest { name: string; result: string; detail?: Record<string, unknown>; output?: string }

export interface ModelEval { at?: string; result: string; model_cd?: string; provider?: string; tests?: EvalTest[] }

export interface ModelDetail extends ModelRow {
  upstream_files: UpstreamFile[]; license_sha256: string | null; license_note: string | null; converter: string | null;
  eval: ModelEval | null; actions: ("approve" | "stop" | "retire")[]; history: ModelHistory[];
}

/** 상태 이력: 감사 `모델반입` 중 이 모델의 것(오래된 것부터) */
export interface ModelHistory { seq: number; at: string | null; actor_kind: string; actor_id: string | null; result: string; note: string | null }

export interface ModelList {
  models: ModelRow[];
  local: { enabled: boolean; model_cd: string; provider: string };
}
