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
  evidence: EvidenceItem[];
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
export interface LgStatus {
  switch: { enabled: boolean; file_enabled: boolean; screen_enabled: boolean; changed_by: string | null; changed_at: string | null; reason: string | null };
  breaker: { provider: string; state: string; changed_at: string | null; open_until: string | null; stats: Record<string, unknown> | null };
  model: { provider: string; region: string; model_id: string; endpoint: string; thinking: string; max_tokens: Record<string, number> };
  calls_24h: Record<string, number>;
  agents: { agent_cd: string; purpose: string; limits: Record<string, number>; today: Record<string, number> }[];
}
