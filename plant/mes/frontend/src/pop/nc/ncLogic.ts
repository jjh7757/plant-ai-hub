// P05-07 부적합 발행의 순수 함수: 서버 창 값(form) → 화면 상태, 필수 칸 검사, 보낼 본문, 대상 글, 버튼 막기.
// 무엇이 막히는지는 서버가 준 `buttons`가 정하고 화면은 거기에 필수 칸(설계서의 ★)과 처리 중만 더한다.
import type { FileB64, NcBtn, NcrCtx, NcrForm, NcrSaveBody, NcTargetIn, NcTargetRow } from "./ncApi";

/** 대상 구분 (5516). 서버 `TARGET_KINDS`와 같은 이름 */
export const TARGET_KINDS = ["이음", "피스", "식별표", "생산Lot", "품목", "PWHT차지"] as const;

export interface FormState {
  defect_type_seq: number | null;
  defect_cause_cd: string;
  content: string;
  found_via: string;
  proposed_disp: string;
}

export const EMPTY_STATE: FormState = { defect_type_seq: null, defect_cause_cd: "", content: "", found_via: "", proposed_disp: "" };

/** 서버 창 값 → 처음 칸 값. 이어서 여는 초안이 있으면 그 문구·유형이 이미 form에 실려 있다 */
export function initState(form: NcrForm): FormState {
  return {
    defect_type_seq: form.defect_type_seq ?? null,
    defect_cause_cd: "",
    content: form.content ?? "",
    found_via: form.found_via || form.via_options[0] || "",
    proposed_disp: "",
  };
}

/** 대상을 다시 읽은 뒤(form 다시 받음) 사람이 이미 넣은 값은 두고, 비어 있는 칸만 서버 값으로 채운다 */
export function mergeState(prev: FormState, form: NcrForm): FormState {
  const next = initState(form);
  return {
    defect_type_seq: prev.defect_type_seq ?? next.defect_type_seq,
    defect_cause_cd: prev.defect_cause_cd,
    content: prev.content.trim() ? prev.content : next.content,
    found_via: prev.found_via || next.found_via,
    proposed_disp: prev.proposed_disp,
  };
}

/** 필수 칸(★) 가운데 빈 것의 이름. 순서는 설계서 5.7절 "내용" 구역 */
export function missingFields(st: FormState): string[] {
  const out: string[] = [];
  if (!st.found_via) out.push("발견경로");
  if (!st.content.trim()) out.push("부적합 내용");
  if (st.defect_type_seq === null) out.push("불량유형");
  return out;
}

/** 맥락의 대상 → 창 안의 대상 행. 서버가 확인한 `form.targets`가 있으면 그것을 쓴다 */
export function ctxTargets(ctx: Record<string, unknown> | undefined): NcTargetIn[] {
  const raw = ctx?.targets;
  return Array.isArray(raw) ? (raw.filter((t) => t && typeof t === "object") as NcTargetIn[]) : [];
}

/** 창을 연 맥락 → 서버에 보낼 맥락 (worker_seq·term_seq·channel은 서버가 바꾼다) */
export function ctxOf(raw: Record<string, unknown> | undefined, targets: NcTargetIn[]): NcrCtx {
  const c = (raw ?? {}) as Partial<NcrCtx>;
  return {
    channel: "POP",
    wo_seq: Number(c.wo_seq ?? 0),
    result_seq: c.result_seq ?? null,
    worker_seq: c.worker_seq ?? null,
    term_seq: c.term_seq ?? null,
    targets,
    found_insp_seq: c.found_insp_seq ?? null,
    src: c.src ?? "MANUAL",
    src_seq: c.src_seq ?? null,
  };
}

/** 사람이 넣은 대상 한 줄(구분·번호·차수·수량) → 맥락의 대상. 번호가 비면 null */
export function manualTarget(kind: string, no: string, rev: string, qty: string): NcTargetIn | null {
  const n = no.trim();
  if (!n) return null;
  const t: NcTargetIn = { target_kind: kind, target_no: n };
  if (kind === "이음" && rev.trim() !== "" && Number.isFinite(Number(rev))) t.defect_rev = Number(rev);
  if (kind !== "이음" && qty.trim() !== "" && Number.isFinite(Number(qty)) && Number(qty) > 0) t.qty = Number(qty);
  return t;
}

/** 서버가 확인한 대상 행 → 맥락의 대상 (다시 form을 부를 때) */
export function rowToTarget(r: NcTargetRow): NcTargetIn {
  const t: NcTargetIn = { target_kind: r.target_kind, target_no: r.target_no ?? undefined, defect_rev: r.defect_rev, qty: r.qty };
  if (r.joint_seq) t.joint_seq = r.joint_seq;
  if (r.piece_seq) t.piece_seq = r.piece_seq;
  if (r.tag_seq) t.tag_seq = r.tag_seq;
  if (r.prod_lot_seq) t.prod_lot_seq = r.prod_lot_seq;
  if (r.item_seq && r.target_kind === "품목") t.item_seq = r.item_seq;
  if (r.charge_seq) t.charge_seq = r.charge_seq;
  return t;
}

/** 대상 행의 글: "원주 용접부 HPEV-CW-017 R0" / "피스 MI…-01 × 2" */
export function targetLine(r: NcTargetRow): string {
  const name = r.target_kind === "이음" ? `${r.jt_name || "이음"} ${r.target_no ?? ""}` : `${r.target_kind} ${r.target_no ?? ""}`;
  const rev = r.target_kind === "이음" && r.defect_rev !== null && r.defect_rev !== undefined ? ` R${r.defect_rev}` : "";
  const qty = r.target_kind !== "이음" && Number(r.qty) !== 1 ? ` × ${trimQty(r.qty)}` : "";
  return `${name.trim()}${rev}${qty}`;
}

/** 이음 행의 덧붙임: 용접사 스탬프·WPS·작업지시 (있는 것만) */
export function jointExtra(r: NcTargetRow): string {
  if (r.target_kind !== "이음") return "";
  const parts: string[] = [];
  if (r.stamps && r.stamps.length) parts.push(`용접사 ${r.stamps.join(", ")}`);
  if (r.wps_no) parts.push(`WPS ${r.wps_no}`);
  if (r.wo_no) parts.push(`작업지시 ${r.wo_no}`);
  return parts.join(" · ");
}

/** 수량 글에서 뒤 0을 뗀다 ("2.0000" → "2") */
export function trimQty(q: string | number): string {
  const s = String(q);
  return s.includes(".") ? s.replace(/0+$/, "").replace(/\.$/, "") : s;
}

/** "원주 용접부 HPEV-CW-017 외 2" 같은 서버 대상 글이 없으면 대상 행에서 만든다 */
export function targetText(form: NcrForm | null): string {
  if (!form) return "";
  if (form.target_text) return form.target_text;
  const r = form.targets;
  if (!r.length) return "";
  return r.length > 1 ? `${targetLine(r[0])} 외 ${r.length - 1}` : targetLine(r[0]);
}

export type NcAct = "초안" | "발행";

export interface BtnState { enabled: boolean; reason: string }

/** [초안 저장]·[발행] 막기: 처리 중 → 서버가 준 사유 → 필수 칸 순서 */
export function actButton(form: NcrForm | null, act: NcAct, st: FormState, busy: boolean, done: boolean): BtnState {
  if (!form) return { enabled: false, reason: "창 값을 받는 중입니다." };
  if (busy) return { enabled: false, reason: "처리 중입니다." };
  if (done) return { enabled: false, reason: "이미 처리했습니다." };
  const sb: NcBtn = act === "초안" ? form.buttons.draft : form.buttons.issue;
  if (!sb.enabled) return { enabled: false, reason: sb.reason ?? form.error?.message ?? "" };
  const miss = missingFields(st);
  if (miss.length) return { enabled: false, reason: `${miss.join("·")}을(를) 넣으십시오.` };
  return { enabled: true, reason: "" };
}

/** 서버에 보낼 본문. 비워 둘 수 있는 칸은 비어 있으면 싣지 않는다 */
export function buildBody(ctx: NcrCtx, act: NcAct, st: FormState, files: FileB64[]): NcrSaveBody {
  const b: NcrSaveBody = { ctx, act, content: st.content.trim(), found_via: st.found_via };
  if (st.defect_type_seq !== null) b.defect_type_seq = st.defect_type_seq;
  if (st.defect_cause_cd) b.defect_cause_cd = st.defect_cause_cd;
  if (st.proposed_disp) b.proposed_disp = st.proposed_disp;
  if (files.length) b.files = files;
  return b;
}

/** 이어서 여는 초안 안내 문구 */
export function existingText(form: NcrForm | null): string {
  const e = form?.existing;
  if (!e) return "";
  return e.ncr_no
    ? `같은 검사·대상의 부적합 ${e.ncr_no}(${e.detail_step_name ?? ""})이 이미 있습니다.`
    : `검사 확정이 만든 초안(${e.detail_step_name ?? "초안"})이 있습니다. 이어서 고쳐 발행하십시오.`;
}

/**
 * [부적합관리]가 여는 맥락: 서버가 준 `targets`가 비어 있고 패널이 고른 이음이 있으면 그 이음을 대상으로 채운다
 * (검사가 넘기는 `OpenNcr.targets`와 같은 모양). 이미 대상이 있으면 그대로. 서버 `form`이 다시 확인한다.
 */
export function ctxWithPicked(ctx: Record<string, unknown>, picked: { joint_seq: number; joint_no: string; defect_rev: number } | null): Record<string, unknown> {
  const has = Array.isArray(ctx.targets) && ctx.targets.length > 0;
  if (has || !picked) return ctx;
  return { ...ctx, targets: [{ target_kind: "이음", joint_seq: picked.joint_seq, target_no: picked.joint_no, defect_rev: picked.defect_rev, qty: 1 }] };
}

/** 저장 뒤 안내: 서버 message 아래에 더해진 대상·담지 못한 대상을 서버가 준 번호 그대로 보인다 */
export function savedLines(r: { message: string; added?: string[]; uncovered?: string[] }): string[] {
  const out = [r.message];
  if (r.added && r.added.length) out.push(`대상 ${r.added.length}건을 더했습니다: ${r.added.join(", ")}`);
  if (r.uncovered && r.uncovered.length) out.push(`담지 못한 대상: ${r.uncovered.join(", ")}`);
  return out;
}
