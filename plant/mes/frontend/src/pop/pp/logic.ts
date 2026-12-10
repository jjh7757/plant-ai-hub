// POP 실적 화면의 순수 함수: 버튼 활성 조건, 수량 검증, 시각 계산, 응답 → 표시 값 변환.
// 화면 코드와 분리해 vitest로 확인한다(logic.test.ts). 서버가 다시 검사하므로 여기는 편의·안내다.
import type { CutPieceBody, OpenCard, PanelItem, PanelState } from "./ppApi";

// ---------------------------------------------------------------- 기본 목록
// 목록은 서버(`GET /api/v1/pop/pp/codes`, codesStore.ts)에서 읽는다. 아래는 읽기에 실패했을 때만 쓰는 기본 목록(seed 3504·3513 값).

/** 3504 작업정지사유. `suggest`는 사유의 추가 열 `권하는 호출구분`(설계서가 값을 적은 것은 검사대기 → 품질 하나) */
export const STOP_REASONS: { name: string; suggest?: string }[] = [
  { name: "자재대기" }, { name: "검사대기", suggest: "품질" }, { name: "도면·지시 확인" }, { name: "공구·장비 고장" },
  { name: "크레인·운반 대기" }, { name: "안전 조치" }, { name: "회의·교육" }, { name: "기타" },
];
/** 3513 이기방법 */
export const TRANSFER_METHODS = ["각인", "스텐실", "마커", "꼬리표", "색구분"];
/** 정지·빠짐 사유(5.4절 [빼기] 사유) */
export const LEAVE_REASONS = ["다른 작업", "퇴근", "기타"];

export const suggestCallKind = (stopReasonName: string | null | undefined, reasons: { name: string; suggest?: string }[] = STOP_REASONS) =>
  reasons.find((r) => r.name === stopReasonName)?.suggest ?? null;

// ---------------------------------------------------------------- 수량

const DEC = /^\d+(\.\d+)?$/;
/** 수량 글 → 숫자. 비었으면 0, 형식이 틀리면 null */
export function parseQty(v: string): number | null {
  const t = v.trim();
  if (t === "") return 0;
  if (!DEC.test(t)) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

/** 뒤 0을 뗀 수량 글(서버 값 모양과 같게). 보낼 때 쓴다 */
export function qtyText(v: string): string {
  const n = parseQty(v);
  if (n === null) return v;
  return String(n);
}

/** 화면에 보이는 수량: 문자열 그대로(서버가 뒤 0을 뗐다), 없으면 "0" */
export const showQty = (v: string | number | null | undefined) => (v === null || v === undefined || v === "" ? "0" : String(v));

export type Output = "단품" | "선입선출";
export const outputOf = (name: string | null | undefined): Output => (name === "선입선출" ? "선입선출" : "단품");

/** 단품 [양품등록]·[불량등록]이 쌓아 둔 저장 전 수량 */
export type Pending = null | { kind: "good" } | { kind: "bad"; defect: string };

export interface CloseInput {
  output: Output;
  isProcDone: boolean;
  /** 선입선출 키패드로 넣은 수량(글) */
  good: string;
  bad: string;
  defect: string;
  pending: Pending;
}
export interface CloseCheck { ok: boolean; message: string | null; body: { is_proc_done: boolean; good_qty?: string; bad_qty?: string; defect_type_cd?: string } }

/**
 * 종료 요청의 수량 부분을 만들고 틀린 입력을 미리 알린다(5.7절 규칙 — 수량).
 * 단품: 수량 칸은 잠긴다. [양품등록] = 공정완료 + 양품 기본값, [불량등록] = 공정완료 + 불량 1 + 불량코드.
 * 선입선출: 양품·불량을 키패드로, 불량 > 0이면 불량유형 필요, 공정완료는 따로.
 */
export function buildClose(i: CloseInput): CloseCheck {
  if (i.output === "단품") {
    if (!i.pending) return { ok: true, message: null, body: { is_proc_done: i.isProcDone } };
    if (i.pending.kind === "good") return { ok: true, message: null, body: { is_proc_done: true } };
    const d = i.pending.defect.trim();
    if (!d) return { ok: false, message: "불량코드를 먼저 고르십시오.", body: { is_proc_done: true, bad_qty: "1" } };
    return { ok: true, message: null, body: { is_proc_done: true, bad_qty: "1", defect_type_cd: d } };
  }
  const g = parseQty(i.good), b = parseQty(i.bad);
  if (g === null || b === null) return { ok: false, message: "수량은 숫자로 넣으십시오.", body: { is_proc_done: i.isProcDone } };
  const body: CloseCheck["body"] = { is_proc_done: i.isProcDone, good_qty: qtyText(i.good || "0"), bad_qty: qtyText(i.bad || "0") };
  if (b > 0) {
    if (!i.defect.trim()) return { ok: false, message: "불량이 있으면 불량코드를 고르십시오.", body };
    body.defect_type_cd = i.defect.trim();
  }
  return { ok: true, message: null, body };
}

/** 선입선출: 이번 수량을 더한 누계가 지시수량을 넘는지 */
export function overPlan(plan: string, goodTotal: string, badTotal: string, addGood: string, addBad: string): boolean {
  const p = parseQty(plan), a = parseQty(goodTotal), b = parseQty(badTotal), g = parseQty(addGood), d = parseQty(addBad);
  if ([p, a, b, g, d].some((x) => x === null)) return false;
  return (a as number) + (b as number) + (g as number) + (d as number) > (p as number) + 1e-9;
}

/** 진행률 글 "50%" */
export const pctText = (pct: number | null | undefined) => `${Math.max(0, Math.min(100, Math.round(pct ?? 0)))}%`;

// ---------------------------------------------------------------- 시각

const pad = (n: number) => String(n).padStart(2, "0");
const ISO = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?/;

function parts(iso: string) {
  const m = ISO.exec(iso);
  if (!m) return null;
  return { y: +m[1], mo: +m[2], d: +m[3], h: +m[4], mi: +m[5], s: m[6] ? +m[6] : 0 };
}
const toDate = (iso: string) => { const p = parts(iso); return p ? new Date(p.y, p.mo - 1, p.d, p.h, p.mi, p.s) : null; };
export const toIso = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;

/** 시각 글에서 `HH:MM` */
export const hm = (iso: string | null | undefined) => { const p = iso ? parts(iso) : null; return p ? `${pad(p.h)}:${pad(p.mi)}` : "—"; };
/** `MM-DD HH:MM` */
export const mdhm = (iso: string | null | undefined) => { const p = iso ? parts(iso) : null; return p ? `${pad(p.mo)}-${pad(p.d)} ${pad(p.h)}:${pad(p.mi)}` : "—"; };

/** `iso`에서 `minutes`분을 뺀 시각(초 단위 ISO) */
export function minusMinutes(iso: string, minutes: number): string {
  const d = toDate(iso);
  if (!d) return iso;
  d.setMinutes(d.getMinutes() - minutes);
  return toIso(d);
}

/** 종료 시각 당기기 단추 값: 지금(0)부터 `backMin`분 앞까지 */
export function endBackChoices(backMin: number): number[] {
  const all = [0, 5, 10, 15, 30];
  return all.filter((m) => m <= backMin);
}

/** `<input type="datetime-local">` 값("YYYY-MM-DDTHH:MM") ↔ 서버 시각 */
export const toLocalInput = (iso: string | null | undefined) => { const p = iso ? parts(iso) : null; return p ? `${p.y}-${pad(p.mo)}-${pad(p.d)}T${pad(p.h)}:${pad(p.mi)}` : ""; };
export const fromLocalInput = (v: string): string | null => (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(v) ? `${v}:00` : null);

/** 분 → "1시간 5분" 또는 "35분" */
export function minText(min: number | null | undefined): string {
  const m = Math.max(0, Math.round(min ?? 0));
  return m >= 60 ? `${Math.floor(m / 60)}시간 ${m % 60}분` : `${m}분`;
}

// ---------------------------------------------------------------- 버튼·표시

/** 시작 버튼을 누르기 전에 물을 경고("예정 시작 전·시작늦음"). 없으면 null */
export const startWarn = (confirm: string | null | undefined) => (confirm && confirm.trim() ? confirm : null);

/** ④ 열린 작업 한 줄: "0003 13:00~ 2명" + 정지 중이면 표시 */
export function openCardLine(c: OpenCard): string {
  const base = `${c.result_no} ${c.wo_tail} ${hm(c.start_at)}~ ${c.worker_cnt}명`;
  return c.paused ? `${base} · 정지 중 ${c.paused_min ?? 0}분` : base;
}

/** "대표 외 n명" */
export const repText = (name: string | null | undefined, others: number) => `${name ?? "—"}${others > 0 ? ` 외 ${others}명` : ""}`;

/** ⑤ 칸 위의 늦음 표시 "종료늦음 1일" */
export const lateText = (name: string | null | undefined, days: number | null | undefined) => (name ? `${name}${days ? ` ${days}일` : ""}` : "");

/** P03-02 행의 표시 기호: 중단 ■, H 대기 ◆, 재작업 R + 원부적합번호 */
export function marks(r: { is_stopped?: boolean; status_name?: string; hold_wait?: boolean; is_rework?: boolean; ncr_no?: string | null }): string[] {
  const out: string[] = [];
  if (r.is_stopped || r.status_name === "중단") out.push("■ 중단");
  if (r.hold_wait) out.push("◆ H 대기");
  if (r.is_rework) out.push(`R${r.ncr_no ? ` ${r.ncr_no}` : ""}`);
  return out;
}

/** P03-02 시작 판정 칸: 가능 / 막힘 사유 */
export const startJudge = (r: { start_ok: boolean; start_message: string | null; start_warn?: string | null }) =>
  r.start_ok ? (r.start_warn ? `가능 (${r.start_warn})` : "가능") : (r.start_message || "막힘");

/** 패널을 슬롯(작업조건·품질검사)별로 나눈다. 한 자리에는 패널 하나다 */
export function panelOf(panels: PanelItem[] | undefined, slot: string): PanelItem | null {
  return (panels ?? []).find((p) => p.slot_name === slot) ?? null;
}

/** 패널이 없고 ⑥ 자리면 작업표준서 카드를 그린다(5.1절 ⑥) */
export const showStdCard = (panels: PanelItem[] | undefined) => panelOf(panels, "작업조건") === null;

/** 패널 `state`의 막는 문구들(없으면 빈 배열). 틀이 그대로 보인다 */
export const panelMessages = (s: PanelState | null | undefined): string[] => (s?.messages ?? []).filter((m) => m && m.trim());

/** 패널 진척 글 "이음 60/60" 또는 "절단 2" */
export function progressText(p: { done: number; total: number | null; label: string } | null | undefined): string {
  if (!p) return "";
  return p.total === null || p.total === undefined ? `${p.label} ${p.done}` : `${p.label} ${p.done}/${p.total}`;
}

/** 관리자호출 띠 글: 열린 호출이 있으면 상태("호출"·"접수") */
export function callLabel(calls: { status_name: string }[] | undefined): string {
  if (!calls || calls.length === 0) return "";
  return calls.some((c) => c.status_name === "접수") ? "접수" : "호출";
}

/** 정지 중 안내 "정지 중 12분" */
export const pausedText = (c: { paused: boolean; paused_min: number | null; stop_reason_name: string | null }) =>
  c.paused ? `정지 중 ${c.paused_min ?? 0}분${c.stop_reason_name ? ` (${c.stop_reason_name})` : ""}` : "";

// ---------------------------------------------------------------- 확인 창 문구

export interface BusyDetail { workers?: { worker_name: string; result_no: string; term_no: string | null }[]; confirmable?: boolean; overlaps?: { worker_name: string; result_no: string }[] }
/** `worker_busy` 확인 문구: "POP-P1-006의 WR… 작업에서 빼고 넣습니까?" */
export function busyMessage(d: BusyDetail): string {
  const w = d.workers ?? [];
  if (w.length === 0) return "다른 작업에서 빼고 넣습니까?";
  return w.map((x) => `${x.worker_name}: ${x.term_no ?? "다른 단말"}의 ${x.result_no} 작업`).join(", ") + "에서 빼고 넣습니까?";
}

/** 마지막 작업자를 빼려는지(5.4절 규칙 ④) — 열린 행이 하나뿐이면 종료로 안내한다 */
export const isLastWorker = (rows: { to_at: string | null }[]) => rows.filter((r) => !r.to_at).length <= 1;

// ---------------------------------------------------------------- 절단 패널

export interface CutPieceDraft { length: string; qty: string; dims: string; method: string; mark: string; location: string; inputNow: boolean }
export const emptyPiece = (method = "", inputNow = false): CutPieceDraft => ({ length: "", qty: "", dims: "", method, mark: "", location: "", inputNow });

/** 피스 시트 한 줄 → 요청. 길이 단위 품목은 길이(mm), 그 밖은 수량. 틀리면 `null`과 안내 */
export function pieceBody(p: CutPieceDraft, byLength: boolean): { body: CutPieceBody | null; message: string | null } {
  if (!p.method) return { body: null, message: "이기방법을 고르십시오." };
  const out: CutPieceBody = { transfer_method: p.method };
  if (byLength) {
    const n = parseQty(p.length);
    if (n === null || n <= 0) return { body: null, message: "피스 길이(mm)를 넣으십시오." };
    out.length_mm = n;
  } else {
    const n = parseQty(p.qty);
    if (n === null || n <= 0) return { body: null, message: "피스 수량을 넣으십시오." };
    out.qty = qtyText(p.qty);
  }
  if (p.dims.trim()) out.dims_text = p.dims.trim();
  if (p.mark.trim()) out.transfer_mark = p.mark.trim();
  if (p.location.trim()) out.location = p.location.trim();
  if (p.inputNow) out.input_now = true;
  return { body: out, message: null };
}

/** 길이 단위 품목인가(단위 M) */
export const isLengthUnit = (unit: string | null | undefined) => (unit ?? "").toUpperCase() === "M";

/** 열린 실적 카드 기준으로 [저장] 가능한지(5.2절 틀이 먼저 막는 것). 패널 state가 있으면 그 `can_save`를 따른다 */
export function cutCanSave(state: PanelState | null | undefined, hasOpen: boolean, paused: boolean): boolean {
  if (state) return state.can_save;
  return hasOpen && !paused;
}
