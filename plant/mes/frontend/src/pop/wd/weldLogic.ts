// 용접 패널·창(P04-01~05)의 순수 함수: 이음 상태의 표시와 색, 버튼 켜짐, 막는 코드의 묶음, 확인 창 종류, 요청 본문 만들기.
// 판정(막는 조건)은 서버가 하고 화면은 사유를 그대로 보인다. 여기서는 빈 칸·형식만 거른다.
import type { BtnState, CardButtons, FitupBody, PassBody, CompleteBody, ExcavationBody, WeldProgress, WeldState, WelderRow, WpsInfo, JointCard } from "./weldApi";

export const FN_FITUP = "WD.FITUP.RECORD";
export const FN_WELD = "WD.WELD.RECORD";
export const FN_PREP = "WD.REPAIR.PREP";

export const LAYERS = ["가용접", "루트", "필러", "캡", "이면"] as const;
export const VT_ITEMS = ["비드 외관", "언더컷", "표면 기공·균열", "덧살 높이", "스패터·아크 스트라이크"] as const;

// ---------------------------------------------------------------- 이음 상태

/** 이음 상태 이름 → 목록의 색 칸. "보수 대기"는 상태 글(`status_text`)로 알아본다 */
export function jointStatusStyle(statusName: string, statusText?: string): { text: string; cls: string } {
  const text = statusText || statusName;
  if (text.startsWith("보수 대기")) return { text, cls: "bg-orange-100 text-orange-800" };
  switch (statusName) {
    case "미착수": return { text, cls: "bg-slate-200 text-slate-700" };
    case "취부": return { text, cls: "bg-sky-100 text-sky-800" };
    case "용접": return { text, cls: "bg-indigo-100 text-indigo-800" };
    case "검사대기": return { text, cls: "bg-amber-100 text-amber-800" };
    case "합격": return { text, cls: "bg-emerald-100 text-emerald-800" };
    case "불합격": return { text, cls: "bg-red-100 text-red-700" };
    case "보수": return { text, cls: "bg-orange-100 text-orange-800" };
    default: return { text, cls: "bg-slate-100 text-slate-600" };
  }
}

/** 보수 차수 표시: R0·R1 … */
export const repairText = (rev: number | null | undefined) => `R${rev ?? 0}`;

/** 목록 줄의 "다음 할 일" 강조(막힘이면 붉게) */
export const nextActionCls = (next: string, blocked: boolean) => (blocked ? "text-red-700" : next === "끝" || next === "검사 대기" ? "text-slate-500" : "font-semibold text-sky-800");

/** 머리 줄의 진척 글: "용접 60/60 이음" / "보수 이음" */
export const progressText = (p: WeldProgress | null | undefined) => (p ? `용접 ${p.done}/${p.total ?? "?"} ${p.label}` : "");

/** 머리 줄의 상태별 수: 용접·합격은 빼고 검사대기·불합격·보수만 보인다(5.1절) */
export function countsText(counts: Record<string, number> | null | undefined): string {
  const c = counts ?? {};
  return ["검사대기", "불합격", "보수"].filter((k) => (c[k] ?? 0) > 0).map((k) => `${k} ${c[k]}`).join(" · ");
}

export const mdhm = (iso: string | null | undefined) => (iso ? `${iso.slice(5, 10)} ${iso.slice(11, 16)}` : "—");
export const hhmm = (iso: string | null | undefined) => (iso ? iso.slice(11, 16) : "—");

/** 거르기 이름의 기본(서버가 `filters[]`를 주면 그것을 쓴다) */
export const DEFAULT_FILTERS = ["할 일", "취부", "용접 중", "용접완료", "모두"];

// ---------------------------------------------------------------- 버튼

export interface ShownBtn { show: boolean; enabled: boolean; reason: string | null }
export interface CardButtonView { fitup: ShownBtn; pass: ShownBtn; pass_end: ShownBtn; complete: ShownBtn; repair_prep: ShownBtn }

const NO_OPEN = "작업을 시작한 뒤에 기록할 수 있습니다.";
const FRAME_REASON: Record<string, string> = {
  PP_NO_OPEN: NO_OPEN,
  PP_PAUSED: "작업 정지 중에는 기록할 수 없습니다.",
  PP_CANNOT_START: "이 작업지시는 지금 시작할 수 없어 기록할 수 없습니다.",
};

/**
 * 패널 상태가 저장을 막는 사유(없으면 null). 열린 실적이 없으면 저장 버튼을 끈다(6.1절 `open_result`).
 * `can_save` 거짓이면 일람표 미확정 등 — 사유는 `messages[0]`.
 */
export function saveBlockReason(state: WeldState | null | undefined, hasOpenResult: boolean): string | null {
  if (state?.frame_block) return FRAME_REASON[state.frame_block] ?? NO_OPEN;
  if (!hasOpenResult) return NO_OPEN;
  if (state && state.can_save === false) return state.messages[0] ?? "지금은 기록할 수 없습니다.";
  return null;
}

/** 서버가 준 카드 버튼 + 작업자의 기능 목록 + 저장 막힘 → 화면 버튼. 기능이 없으면 숨기고(서버가 다시 막는다), 재작업지시가 아니면 [보수 준비]를 숨긴다 */
export function cardButtons(b: CardButtons | null | undefined, funcs: readonly string[], isRework: boolean, blockReason: string | null): CardButtonView {
  const mk = (src: BtnState | undefined, fn: string, visible = true): ShownBtn => {
    const show = visible && funcs.includes(fn);
    if (!src) return { show, enabled: false, reason: "이음을 고르십시오." };
    if (blockReason) return { show, enabled: false, reason: blockReason };
    return { show, enabled: src.enabled, reason: src.enabled ? null : src.reason };
  };
  return {
    fitup: mk(b?.fitup, FN_FITUP, !isRework),
    pass: mk(b?.pass_start, FN_WELD),
    // 진행 중 패스가 있으면 [패스] 창에서 끝낸다. 시작할 수 없어도(진행 중) 창은 열 수 있어야 한다
    pass_end: mk(b?.pass_end, FN_WELD),
    complete: mk(b?.complete, FN_WELD),
    repair_prep: mk(b?.repair_prep, FN_PREP, isRework),
  };
}

/** [패스] 버튼이 창을 열 수 있는가: 새 패스를 시작할 수 있거나 진행 중 패스를 끝낼 수 있으면 열린다 */
export const passDialogOpen = (v: CardButtonView) => v.pass.show && (v.pass.enabled || v.pass_end.enabled);
export const passDialogReason = (v: CardButtonView) => (passDialogOpen(v) ? null : v.pass.reason ?? v.pass_end.reason);

// ---------------------------------------------------------------- 막는 코드

/** 막는 코드(7.9절)의 무리 이름. 문구는 서버가 주고, 화면은 무리 이름을 앞에 붙여 눈에 띄게 한다 */
export function blockGroup(code: string | null | undefined): string {
  if (!code) return "";
  if (/^(no_open_result|paused|stopped)$/.test(code)) return "작업";
  if (/^WD_WELDMAP/.test(code)) return "일람표";
  if (/^WD_JOINT/.test(code)) return "이음";
  if (/^WD_REPAIR/.test(code)) return "보수";
  if (code === "WD_FITUP_MISSING") return "취부";
  if (/^WD_WELDER/.test(code)) return "용접사";
  if (/^WD_QUAL/.test(code)) return "자격";
  if (/^WD_(WPS|PURGE)/.test(code)) return code === "WD_WPS_FILLER" ? "재료" : "WPS";
  if (/^WD_CONS/.test(code)) return "재료";
  if (/^WD_(PREHEAT|INTERPASS)/.test(code)) return "온도";
  if (code === "WD_PASS_OPEN") return "패스";
  if (code === "WD_BASE_INPUT_REJECTED") return "모재 투입";
  if (code === "WD_NO_PASS") return "패스";
  if (code === "WD_GAUGE_INVALID") return "온도계";
  return "";
}

/** 막는 코드 앞에 무리 이름을 붙인 줄 글. 무리를 모르면 문구만 */
export function blockLine(code: string | null | undefined, message: string | null | undefined): string {
  const g = blockGroup(code);
  const m = message ?? "";
  return g ? `[${g}] ${m}` : m;
}

/** `WD_BASE_INPUT_REJECTED`의 03 사유 코드를 덧붙인 글 */
export function baseRejectText(message: string, detail: Record<string, unknown>): string {
  const c = detail.mt_code;
  return typeof c === "string" && c ? `${message} (${c})` : message;
}

// ---------------------------------------------------------------- 확인 창(confirm_required)

export type ConfirmKind = "base_input" | "other_wo" | "no_cap";
const CONFIRM_FLAG: Record<ConfirmKind, "confirm_input" | "confirm_other_wo" | "confirm_no_cap"> = {
  base_input: "confirm_input", other_wo: "confirm_other_wo", no_cap: "confirm_no_cap",
};
const CONFIRM_YES: Record<ConfirmKind, string> = { base_input: "투입하고 저장", other_wo: "그래도 진행", no_cap: "완료 저장" };

/** 오류 본문 `detail`에서 확인 창이 필요한 종류를 읽는다. 모르는 종류면 null(그대로 오류로 보인다) */
export function readConfirm(detail: Record<string, unknown>): { kind: ConfirmKind; message: string; flag: string; yes: string } | null {
  const k = detail.kind;
  if (k !== "base_input" && k !== "other_wo" && k !== "no_cap") return null;
  const message = typeof detail.message === "string" && detail.message ? detail.message : "계속합니까?";
  return { kind: k, message, flag: CONFIRM_FLAG[k], yes: CONFIRM_YES[k] };
}

// ---------------------------------------------------------------- 숫자 칸

export const isInt = (v: string) => /^\d{1,4}$/.test(v.trim());
export const isDecimal = (v: string) => /^\d+(\.\d+)?$/.test(v.trim());
const dec = (v: string) => (v.trim() ? String(Number(v.trim())) : undefined);
const num = (v: string) => (v.trim() ? Number(v.trim()) : undefined);

// ---------------------------------------------------------------- 취부(P04-02)

export interface FitupDraft {
  woSeq: number; jointSeq: number;
  gap: string; hilo: string; bevel: string; clean: boolean; purge: boolean; purgeRequired: boolean;
  judge: "" | "합격" | "불합격"; note: string;
  baseA: { kind: string; seq: number } | null; baseB: { kind: string; seq: number } | null;
  tackOn: boolean; tackWelder: number | null; tackIssue: number | null; tackPreheat: string;
}

/** 저장 전에 화면이 거르는 빈 칸. 없으면 null */
export function fitupError(d: FitupDraft): string | null {
  if (!isDecimal(d.gap)) return "루트 간격(mm)을 넣으십시오.";
  if (!isDecimal(d.hilo)) return "단차(mm)를 넣으십시오.";
  if (d.bevel.trim() && !isDecimal(d.bevel)) return "개선 각도를 숫자로 넣으십시오.";
  if (!d.baseA) return "모재 A를 읽으십시오(QR).";
  if (!d.baseB) return "모재 B를 읽으십시오(QR).";
  if (d.purgeRequired && !d.purge) return "WPS가 내부 퍼지를 요구합니다 — 퍼지 준비를 확인하십시오.";
  if (!d.judge) return "판정을 고르십시오.";
  if (d.tackOn) {
    if (!d.tackIssue) return "가용접의 재료 Lot를 고르십시오.";
    if (!isInt(d.tackPreheat)) return "가용접의 예열 측정값(°C)을 넣으십시오.";
  }
  return null;
}

export function buildFitupBody(d: FitupDraft, flags: Record<string, boolean> = {}): FitupBody {
  const b: FitupBody = {
    wo_seq: d.woSeq, joint_seq: d.jointSeq, gap_mm: dec(d.gap)!, hilo_mm: dec(d.hilo)!, clean_ok: d.clean, purge_ok: d.purge, judge: d.judge,
  };
  if (d.bevel.trim()) b.bevel_deg = dec(d.bevel);
  if (d.note.trim()) b.note = d.note.trim();
  if (d.baseA) b.base_a = d.baseA;
  if (d.baseB) b.base_b = d.baseB;
  if (d.tackOn) {
    b.tack = { preheat_c: num(d.tackPreheat)!, ...(d.tackWelder ? { welder_worker_seq: d.tackWelder } : {}), ...(d.tackIssue ? { cons_issue_seq: d.tackIssue } : {}) };
    if (flags.confirm_other_wo) b.tack.confirm_other_wo = true;
  }
  if (flags.confirm_input) b.confirm_input = true;
  return b;
}

// ---------------------------------------------------------------- 패스(P04-03)

/** 이 WPS가 가진 층(층 이름 중복 없이, 가용접·루트·필러·캡·이면 순). 층 정보가 없으면 다섯 층 전부 */
export function layerOptions(wps: WpsInfo | null | undefined): string[] {
  const have = new Set((wps?.layers ?? []).map((l) => l.layer_kind_name).filter((x): x is string => !!x));
  const list = LAYERS.filter((l) => have.has(l));
  return list.length > 0 ? list : [...LAYERS];
}

/** 고른 층의 프로세스(WPS 층에서 정해짐, 회색 표시). 층이 여럿이면 처음 것 */
export const layerProcess = (wps: WpsInfo | null | undefined, layer: string) => wps?.layers.find((l) => l.layer_kind_name === layer)?.process ?? null;
export const layerDia = (wps: WpsInfo | null | undefined, layer: string) => wps?.layers.find((l) => l.layer_kind_name === layer)?.filler_dia_text ?? null;

/** 어느 온도 칸이 필수인가(5.3절): 예열 = 가용접·루트·보수 첫 패스, 층간 = 필러·캡·이면 */
export function tempRequirement(layer: string, isRework: boolean, passCount: number): { preheat: boolean; interpass: boolean } {
  return {
    preheat: layer === "가용접" || layer === "루트" || (isRework && passCount === 0),
    interpass: layer === "필러" || layer === "캡" || layer === "이면",
  };
}

export interface PassDraft {
  woSeq: number; jointSeq: number; layer: string; welderSeq: number | null; issueSeq: number | null;
  dia: string; position: string; preheat: string; interpass: string; amp: string; volt: string; purge: boolean; purgeShown: boolean; note: string;
  isRework: boolean; passCount: number;
}

export function passError(d: PassDraft): string | null {
  if (!d.layer) return "층을 고르십시오.";
  if (!d.welderSeq) return "용접사를 고르십시오.";
  const req = tempRequirement(d.layer, d.isRework, d.passCount);
  if (req.preheat && !isInt(d.preheat)) return "예열 측정값(°C)을 넣으십시오.";
  if (req.interpass && !isInt(d.interpass)) return "층간 측정값(°C)을 넣으십시오.";
  if (d.preheat.trim() && !isInt(d.preheat)) return "예열 측정값을 정수로 넣으십시오.";
  if (d.interpass.trim() && !isInt(d.interpass)) return "층간 측정값을 정수로 넣으십시오.";
  if (d.dia.trim() && !isDecimal(d.dia)) return "지름을 숫자로 넣으십시오.";
  if (d.amp.trim() && !isDecimal(d.amp)) return "전류를 숫자로 넣으십시오.";
  if (d.volt.trim() && !isDecimal(d.volt)) return "전압을 숫자로 넣으십시오.";
  return null;
}

/** `passes/check`와 `passes`가 같이 받는 본문. 빈 칸은 싣지 않는다(서버가 기본값을 채운다) */
export function buildPassBody(d: PassDraft, flags: Record<string, boolean> = {}): PassBody {
  const b: PassBody = { wo_seq: d.woSeq, joint_seq: d.jointSeq, layer_kind: d.layer };
  if (d.welderSeq) b.welder_worker_seq = d.welderSeq;
  if (d.issueSeq) b.cons_issue_seq = d.issueSeq;
  if (d.dia.trim()) b.filler_dia_mm = dec(d.dia);
  if (d.position.trim()) b.position = d.position.trim().toUpperCase();
  if (d.preheat.trim()) b.preheat_c = num(d.preheat);
  if (d.interpass.trim()) b.interpass_c = num(d.interpass);
  if (d.amp.trim()) b.amp = dec(d.amp);
  if (d.volt.trim()) b.volt = dec(d.volt);
  if (d.purgeShown) b.purge_ok = d.purge;
  if (d.note.trim()) b.note = d.note.trim();
  if (flags.confirm_other_wo) b.confirm_other_wo = true;
  return b;
}

/** 로그인한 사람이 용접사 후보 목록에 없을 때도 "나"를 기본으로 보인다 */
export function welderChoices(welders: readonly WelderRow[], me: { worker_seq: number; name: string }): { worker_seq: number; label: string; stamp: string | null; quals: WelderRow["quals"] }[] {
  const rows = welders.map((w) => ({ worker_seq: w.worker_seq, label: `${w.stamp_no ?? ""} ${w.worker_name ?? ""}`.trim(), stamp: w.stamp_no, quals: w.quals }));
  if (!rows.some((r) => r.worker_seq === me.worker_seq)) rows.unshift({ worker_seq: me.worker_seq, label: `${me.name} (나)`, stamp: null, quals: [] });
  return rows;
}

/** 용접사의 자격 한 줄: "GTAW 유효(만료 2027-07-16) · SMAW 유효" */
export function qualText(quals: WelderRow["quals"]): string {
  if (quals.length === 0) return "";
  return quals.map((q) => `${q.process ?? ""} ${q.state_name}${q.expire_date && q.state_name !== "자격없음" ? `(만료 ${q.expire_date})` : ""}`).join(" · ");
}

/** 진행 중 패스 중 내가 끝내거나 취소할 수 있는 것 */
export const openPasses = (card: Pick<JointCard, "passes"> | null | undefined) => (card?.passes ?? []).filter((p) => p.status_name === "진행");

// ---------------------------------------------------------------- 용접 완료(P04-04)

export interface CompleteDraft { woSeq: number; jointSeq: number; judge: "" | "합격" | "불합격"; checks: string[]; stamp: boolean; note: string }

export function completeError(d: CompleteDraft, openPass: boolean): string | null {
  if (openPass) return "진행 중 패스가 있습니다 — [패스 끝]을 먼저 하십시오.";
  if (!d.judge) return "육안 판정을 고르십시오.";
  return null;
}

export function buildCompleteBody(d: CompleteDraft, files: CompleteBody["files"], flags: Record<string, boolean> = {}): CompleteBody {
  const b: CompleteBody = { wo_seq: d.woSeq, joint_seq: d.jointSeq, vt_judge: d.judge, vt_checks: VT_ITEMS.filter((x) => d.checks.includes(x)), stamp_marked: d.stamp };
  if (d.note.trim()) b.vt_note = d.note.trim();
  if (files && files.length > 0) b.files = files;
  if (flags.confirm_no_cap) b.confirm_no_cap = true;
  return b;
}

/** 최종층(캡) 패스가 있는가 — 목록에 있고 취소가 아닌 패스 */
export const hasCapPass = (passes: readonly { layer_kind_name: string | null; status_name: string | null }[]) => passes.some((p) => p.layer_kind_name === "캡" && p.status_name !== "취소");

// ---------------------------------------------------------------- 보수 준비(P04-05)

export interface ExcDraft { woSeq: number; method: string; depth: string; check: string; judge: "" | "합격" | "불합격" }

export function excavationError(d: ExcDraft): string | null {
  if (!d.method) return "제거 방법을 고르십시오.";
  if (d.depth.trim() && !isDecimal(d.depth)) return "제거 깊이를 숫자로 넣으십시오.";
  if (!d.check) return "제거 확인 방법을 고르십시오.";
  if (!d.judge) return "판정을 고르십시오.";
  return null;
}

export function buildExcavationBody(d: ExcDraft, token: string, files?: ExcavationBody["files"]): ExcavationBody {
  const b: ExcavationBody = { wo_seq: d.woSeq, exc_method: d.method, exc_check: d.check, exc_judge: d.judge, confirm_token: token };
  if (d.depth.trim()) b.exc_depth_mm = dec(d.depth);
  if (files && files.length > 0) b.files = files;
  return b;
}

/** 05 `ncr_repair_allowed`의 결과 글: 참·거짓·판정 못 함(null)을 가린다 */
export function ncrAllowedText(ncr: { ok: boolean | null; message: string } | null | undefined): { tone: "ok" | "no" | "unknown"; text: string } {
  if (!ncr) return { tone: "unknown", text: "부적합 정보를 받지 못했습니다." };
  if (ncr.ok === true) return { tone: "ok", text: ncr.message || "보수할 수 있습니다." };
  if (ncr.ok === false) return { tone: "no", text: ncr.message || "보수를 허락하지 않았습니다." };
  return { tone: "unknown", text: ncr.message };
}

/** 패널 `state`에서 화면이 보이는 줄(메시지)과 막는 코드 */
export const stateMessages = (s: WeldState | null | undefined) => (s?.messages ?? []).filter((m, i, a) => !!m && a.indexOf(m) === i);
