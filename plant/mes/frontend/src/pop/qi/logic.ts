// 05 POP 검사 화면의 순수 함수: 포인트 구분 표시, 버튼 활성 조건, 요청·입회 본문 만들기, 시각 변환.
// 화면 코드와 분리해 vitest로 확인한다(logic.test.ts). 서버가 다시 검사하므로 여기는 편의·안내다.
import type { BtnState, FileB64, JointOpt, ReqAct, ReqBody, ReqRow, WitnessBody, WitnessSelfItem } from "./qiApi";

// ---------------------------------------------------------------- 포인트 구분 (개요 4.5절: H·W·SW·R·A)

export interface KindStyle { text: string; cls: string; hint: string }
const KIND: Record<string, KindStyle> = {
  H: { text: "H", cls: "bg-red-700 text-white", hint: "정지점 — 끝나기 전에는 다음으로 못 간다" },
  W: { text: "W", cls: "bg-amber-500 text-white", hint: "입회점 — 기한이 지나면 입회 없이 진행" },
  SW: { text: "SW", cls: "bg-orange-500 text-white", hint: "표본 입회점" },
  R: { text: "R", cls: "bg-sky-600 text-white", hint: "기록 검토점" },
  A: { text: "A", cls: "bg-violet-600 text-white", hint: "승인점" },
};
/** 포인트 구분을 색·글자로. 모르는 값은 회색 글자 그대로 */
export const kindStyle = (kind: string | null | undefined): KindStyle =>
  (kind ? KIND[kind] : undefined) ?? { text: kind ?? "—", cls: "bg-slate-300 text-slate-700", hint: "" };

/** 포인트 진행(5505) 글의 색: 완료 초록, 포기·면제 회색, 통지·입회확정·요청 파랑, 미도래 옅은 회색 */
export function statusCls(status: string | null | undefined): string {
  switch (status) {
    case "완료": return "text-emerald-700 font-semibold";
    case "포기": case "면제": return "text-slate-500";
    case "요청": case "통지": case "입회확정": return "text-sky-700 font-semibold";
    default: return "text-slate-400";
  }
}

/** 진행 `완료`·`면제`가 아닌 H는 막는 점이다(7.2절 hold_check) */
export const isBlockingPoint = (kind: string | null | undefined, status: string | null | undefined) =>
  kind === "H" && status !== "완료" && status !== "면제";

/** 포인트 한 줄 글 "자체 H 완료 QI-…" */
export function pointText(p: { insp_party_name: string; point_kind_name: string | null; status_name: string | null; insp_no: string | null; req_no?: string | null }): string {
  return [p.insp_party_name, p.point_kind_name, p.status_name ?? "미도래", p.insp_no ?? ""].filter(Boolean).join(" ");
}

/** 머리 줄의 ITP 글: 확정이 아니면 붉게 "ITP 미확정" */
export const itpLabelBad = (itpOk: boolean) => !itpOk;

// ---------------------------------------------------------------- 시각

/** `2026-11-09T10:30:00` → `11-09 10:30` */
export const mdhm = (iso: string | null | undefined) => (iso ? `${iso.slice(5, 10)} ${iso.slice(11, 16)}` : "—");
/** 서버 시각 → `<input type="datetime-local">` 값 `YYYY-MM-DDTHH:MM` */
export const toLocalInput = (iso: string | null | undefined) => (iso ? iso.slice(0, 16) : "");
/** `<input type="datetime-local">` 값 → 서버에 보낼 글(`YYYY-MM-DDTHH:MM`도 받는다) */
export const fromLocalInput = (v: string) => (v.length === 16 ? `${v}:00` : v);
const ms = (iso: string) => new Date(iso.length === 16 ? `${iso}:00` : iso).getTime();

/** 희망 일시가 통지 기한(지금 + lead_h시간)보다 가까운가 (5.2절 규칙 ②, 막지 않는 경고) */
export function noticeShort(wantAt: string, now: string, leadH: number): boolean {
  if (!wantAt || !now || !leadH) return false;
  const w = ms(wantAt);
  const n = ms(now);
  if (Number.isNaN(w) || Number.isNaN(n)) return false;
  return w < n + leadH * 3600_000;
}
export const NOTICE_SHORT_TEXT = "외부 입회 통지 기한 부족 — 검사원과 일정 조정";

// ---------------------------------------------------------------- 버튼 (P05-01)

export interface BtnView { show: boolean; enabled: boolean; reason: string | null }
const view = (b: BtnState | undefined, show = true): BtnView => ({ show, enabled: !!b?.enabled, reason: b?.reason ?? null });

export interface PanelButtons {
  std_doc: BtnView; request: BtnView; witness: BtnView; self_input: BtnView; round_input: BtnView;
}
/**
 * 기능이 없는 사람에게는 버튼을 숨긴다(서버가 다시 막는다). [검사 요청]은 `QI.REQ`, [입회 기록]은 `QI.WITNESS.PROXY`(서버의 `visible`),
 * 자주 입력은 `QI.SELF`, 순회 입력은 `QI.INSPECT`.
 */
export function panelButtons(
  b: { std_doc: BtnState; request: BtnState; witness: BtnState & { visible: boolean }; self_input: { enabled: boolean }; round_input: { enabled: boolean } } | undefined,
  funcs: string[],
): PanelButtons {
  return {
    std_doc: view(b?.std_doc),
    request: view(b?.request, funcs.includes("QI.REQ") || funcs.includes("QI.REQ.ACCEPT")),
    witness: view(b?.witness, !!b?.witness.visible && funcs.includes("QI.WITNESS.PROXY")),
    self_input: view(b?.self_input ? { enabled: b.self_input.enabled, reason: null } : undefined, funcs.includes("QI.SELF")),
    round_input: view(b?.round_input ? { enabled: b.round_input.enabled, reason: null } : undefined, funcs.includes("QI.INSPECT")),
  };
}

/** 자주·순회 칸 글: 확정 기록이 있으면 "날짜 검사자 번호", 없으면 "—" */
export function gridCellText(c: { insp_no: string | null; insp_date: string | null; inspector_name: string | null; status_name: string | null; judge_name: string | null }): string {
  if (!c.insp_no) return "—";
  const d = c.insp_date ? c.insp_date.slice(5, 10) : "";
  const draft = c.status_name === "작성" ? "(작성 중)" : "";
  return [c.judge_name === "합격" ? "✔" : c.judge_name, d, c.inspector_name, c.insp_no, draft].filter(Boolean).join(" ");
}
/** 칸 색: 필요한데 비었거나 합격이 아니면 노랑, 확정 합격 초록, 없으면 회색 */
export function gridCellCls(c: { insp_no: string | null; missing: boolean; judge_name: string | null; status_name: string | null }): string {
  if (c.missing) return "bg-yellow-100 text-yellow-900";
  if (c.insp_no && c.status_name !== "작성") return c.judge_name === "불합격" ? "bg-red-100 text-red-800" : "bg-emerald-50 text-emerald-900";
  return "bg-slate-50 text-slate-400";
}

// ---------------------------------------------------------------- 검사 요청 (P05-02)

export interface ReqDraft {
  woSeq: number | null;
  act: ReqAct | null;
  targetKind: string;
  joints: JointOpt[];
  wantAt: string;
  note: string;
  callSeq?: number | null;
  files: FileB64[];
}

/** 요청 전 입력 점검 — 문구는 서버와 같은 뜻. 빈 글이면 보낼 수 있다 */
export function requestError(d: ReqDraft): string {
  if (!d.woSeq) return "작업지시를 고르지 않았습니다.";
  if (!d.act) return "ITP 활동을 고르십시오.";
  if (d.targetKind === "이음" && d.joints.length === 0) return "대상 이음을 하나 이상 고르십시오.";
  if (!d.wantAt) return "희망 일시를 넣으십시오.";
  if (d.note.length > 500) return "메모는 500자까지입니다.";
  return "";
}

/** `POST requests` 본문. 요청은 고른 활동의 작업지시(`act.wo_seq`)에 건다(서버 12절) — `wo_seq`는 패널의 작업지시를 싣는다 */
export function buildRequestBody(d: ReqDraft): ReqBody {
  const body: ReqBody = { wo_seq: d.woSeq as number, act_seq: (d.act as ReqAct).act_seq, target_kind: d.targetKind, want_at: fromLocalInput(d.wantAt) };
  if (d.targetKind === "이음") body.joints = d.joints.map((j) => ({ joint_seq: j.joint_seq, joint_no: j.joint_no, repair_rev: j.repair_rev, stage: j.stage }));
  if (d.note.trim()) body.note = d.note.trim();
  if (d.callSeq) body.call_seq = d.callSeq;
  if (d.files.length) body.files = d.files;
  return body;
}

/** 활동의 포인트 줄 글 "자체 H · 공인검사원 W" */
export const actPointsText = (a: { points: { insp_party_name: string; point_kind_name: string | null }[] }) =>
  a.points.map((p) => `${p.insp_party_name} ${p.point_kind_name ?? ""}`.trim()).join(" · ");

/** 이음 후보 글 "T-CW-001 R0" */
export const jointText = (j: JointOpt) => `${j.joint_no} R${j.repair_rev ?? 0}${j.stage_name ? ` ${j.stage_name}` : ""}`;

export const REQ_ACCEPT_FUNC = "QI.REQ.ACCEPT";
export const hasFunc = (funcs: string[], f: string) => funcs.includes(f);

/** 요청 취소: 접수 전(`요청`)이고 요청자 본인이거나 접수 기능이 있는 사람(서버 12절) */
export const canCancelReq = (r: Pick<ReqRow, "status_name" | "requested_by">, workerSeq: number, funcs: string[]) =>
  r.status_name === "요청" && (r.requested_by === workerSeq || hasFunc(funcs, REQ_ACCEPT_FUNC));
/** 접수는 `요청`일 때만, 반려는 검사 전(요청·접수·통지중) — 둘 다 `QI.REQ.ACCEPT`(기능이 있을 때만 버튼을 보인다) */
export const canAcceptReq = (r: Pick<ReqRow, "status_name">, funcs: string[]) => r.status_name === "요청" && hasFunc(funcs, REQ_ACCEPT_FUNC);
export const canRejectReq = (r: Pick<ReqRow, "status_name">, funcs: string[]) => ["요청", "접수", "통지중"].includes(r.status_name) && hasFunc(funcs, REQ_ACCEPT_FUNC);

// ---------------------------------------------------------------- 입회 기록 (P05-08)

export const WITNESS_PARTIES = ["공인검사원", "발주처"] as const;
export const JUDGES = ["합격", "불합격", "보류"] as const;

/** 항목판정 기본값: 자체 기록의 판정 이름 */
export const defaultJudge = (it: Pick<WitnessSelfItem, "item_judge_name">) => it.item_judge_name ?? "";

export interface WitnessDraft {
  linkInspSeq: number | null;
  party: string;
  witnessSeq: number | null;
  freeName: string;
  freeOrg: string;
  way: string;
  at: string;
  /** insp_item_seq → 판정 이름 */
  judges: Record<number, string>;
  /** 6034 판정 이름 → 코드 (자체 기록에서 본 것만. 없으면 이름을 그대로 보낸다) */
  judgeCodes?: Record<string, string>;
  opinion: string;
  condition: string;
  files: FileB64[];
  noticeSeq?: number | null;
}

/** 입회자는 명부에서 고르거나(witness_seq) 이름·소속을 글로 넣는다 */
export function witnessError(d: WitnessDraft, itemSeqs: number[], confirm: boolean, selfConfirmed: boolean): string {
  if (!d.linkInspSeq) return "연결할 자체 검사 기록을 고르십시오.";
  if (!d.party) return "주체(공인검사원·발주처)를 고르십시오.";
  if (!d.witnessSeq && !d.freeName.trim()) return "입회자를 고르거나 이름·소속을 넣으십시오.";
  if (!d.way) return "입회방식을 고르십시오.";
  if (!d.at) return "입회 일시를 넣으십시오.";
  if (itemSeqs.some((s) => !d.judges[s])) return "항목판정을 모두 고르십시오.";
  if (d.files.length === 0) return "입회자가 서명한 서명본을 촬영해 첨부하십시오.";
  if (confirm && !selfConfirmed) return "연결한 자체 기록이 확정된 뒤에 확정할 수 있습니다.";
  return "";
}

/** `POST witness` 본문 */
export function buildWitnessBody(d: WitnessDraft, itemSeqs: number[], confirm: boolean): WitnessBody {
  const code = (name: string) => d.judgeCodes?.[name] ?? name;
  const body: WitnessBody = {
    link_insp_seq: d.linkInspSeq as number, insp_party: d.party, witness_way: d.way, witness_at: fromLocalInput(d.at),
    items: itemSeqs.map((s) => ({ insp_item_seq: s, item_judge: code(d.judges[s]) })), files: d.files,
  };
  if (d.witnessSeq) body.witness_seq = d.witnessSeq;
  else { body.witness_name = d.freeName.trim(); if (d.freeOrg.trim()) body.witness_org = d.freeOrg.trim(); }
  if (d.opinion.trim()) body.opinion = d.opinion.trim();
  if (d.condition.trim()) body.condition = d.condition.trim();
  if (confirm) body.confirm = true;
  if (d.noticeSeq) body.notice_seq = d.noticeSeq;
  return body;
}

/** 자체 기록의 항목에서 판정 이름 → 코드 표를 만든다(코드가 7자리로 올 때 입회 판정도 같은 코드로 보내려고) */
export function judgeCodeMap(items: WitnessSelfItem[]): Record<string, string> {
  const m: Record<string, string> = {};
  for (const it of items) if (it.item_judge && it.item_judge_name) m[it.item_judge_name] = it.item_judge;
  return m;
}
