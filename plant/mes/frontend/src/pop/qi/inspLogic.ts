// 05 POP 검사 기록(P05-03~06) 화면의 순수 함수: 항목 판정·범위 표시, 필수 빠짐, 버튼 활성 조건, 막는 코드 → 문구, 요청 본문 만들기.
// 서버가 다시 검사하므로 여기는 편의·안내다(inspLogic.test.ts). 설계서 05 5.3~5.6절·7.5~7.9절.
import type {
  AiImage, BatchBody, GaugeValid, HydroBody, HydroRecord, HydroView, NdeBatch, NdeBatchHead, NdeCounts, NdeHead, NdeJointRow, NdeTarget, PanelStateBase, ReadRow, SelfBody, SelfDraft,
  SelfItem, ShotRow,
} from "./inspApi";
import { fromLocalInput } from "./logic";

// ---------------------------------------------------------------- 숫자

/** 숫자 글이면 수, 아니면 null (빈 글·`-` 따위) */
export function num(v: string | number | null | undefined): number | null {
  if (v === null || v === undefined) return null;
  const t = String(v).trim();
  if (t === "" || !/^-?\d+(\.\d+)?$|^-?\.\d+$/.test(t)) return null;
  return Number(t);
}
/** 소수 자릿수를 맞춘 글 */
const fix = (n: number, d: number) => (Math.round(n * 10 ** d) / 10 ** d).toFixed(d);

// ---------------------------------------------------------------- 상태에서 나온 막는 코드 → 문구 (서버가 `messages`를 주면 그것이 우선)

export const BLOCK_TEXT: Record<string, string> = {
  QI_NDE_OPEN: "판정이 안 된 이음이 있습니다.",
  QI_NDE_DRAFT: "작성 중인 검사 묶음이 있습니다. 확정하십시오.",
  QI_NO_TARGET: "검사할 이음이 없습니다.",
  QI_GAUGE_INVALID: "만료되었거나 교정되지 않은 계측기를 썼습니다.",
  QI_READER_NOT_QUALIFIED: "판독 자격이 없습니다.",
  QI_NO_HYDRO_ACT: "이 공정의 ITP에 수압 활동이 없습니다.",
  QI_HYDRO_OPEN: "자체 수압 기록이 확정·합격이 아닙니다.",
  QI_WITNESS_OPEN: "입회확인이 끝나지 않았습니다.",
  QI_HOLD_SHORT: "유지 시간이 최소 유지 시간보다 짧습니다.",
  QI_HOLD_OPEN: "유지 끝 기록이 없습니다.",
  QI_LEAK_UNCHECKED: "누설 확인 기록이 없습니다.",
  QI_GAUGE_COUNT: "압력계 수가 모자랍니다.",
  QI_SELF_CHECK_MISSING: "필요한 자주검사가 아직 확정되지 않았습니다.",
  QI_ITEM_MISSING: "필수 검사 항목에 확정 결과가 없습니다.",
};
export const blockText = (code: string, message?: string | null) => message || BLOCK_TEXT[code] || code;

/** 패널 `state`의 안내 글(`messages`가 있으면 그것, 없으면 막는 코드를 문구로) */
export function stateLines(st: Pick<PanelStateBase, "messages" | "block_codes"> | null | undefined): string[] {
  if (!st) return [];
  if (st.messages.length > 0) return st.messages;
  return st.block_codes.map((c) => blockText(c));
}
/** 진행 글 "판정 30/60" */
export const progressText = (p: PanelStateBase["progress"]) => (p ? `${p.label} ${p.done}${p.total !== null ? `/${p.total}` : ""}` : "");

// ---------------------------------------------------------------- 계측기 줄 (자주·순회·비파괴 장비·수압 압력계가 같이 쓴다)

export interface GaugeEntry { gauge_no: string; use_role?: string; info: GaugeValid | null }
/** 유효 글 "유효 ~2027-02-14" / "무효 — 메시지" / "확인 전" */
export function gaugeText(g: GaugeEntry): string {
  if (!g.info) return "확인 전";
  if (g.info.valid) return `유효${g.info.due_date ? ` ~${g.info.due_date}` : ""}`;
  return `무효${g.info.message ? ` — ${g.info.message}` : ""}`;
}
/** 저장을 막는 계측기인가(서버가 `block`을 참으로 준 무효). `valid`만 거짓이면 경고뿐 */
export const gaugeBlocks = (g: GaugeEntry) => !!g.info && !g.info.valid && g.info.block;
/** 같은 번호를 두 번 넣지 않는다. 앞뒤 공백·소문자는 정리한다 */
export const normGaugeNo = (s: string) => s.trim().toUpperCase();
export const addGauge = (list: GaugeEntry[], g: GaugeEntry): GaugeEntry[] =>
  list.some((x) => x.gauge_no === g.gauge_no) ? list.map((x) => (x.gauge_no === g.gauge_no ? g : x)) : [...list, g];
/** 오늘 날짜 `YYYY-MM-DD` (서버 시각이 있으면 그것으로). 화면은 인자 없이 부르지 말고 `serverToday()`를 쓴다(브라우저 날짜는 시연 기준일과 다르다). */
export const todayOf = (now?: string | null) => (now && now.length >= 10 ? now.slice(0, 10) : new Date().toISOString().slice(0, 10));

// ---------------------------------------------------------------- P05-03 항목 줄

export interface RowState { value: string; judge: string; note: string }
export const EMPTY_ROW: RowState = { value: "", judge: "", note: "" };
export const ITEM_JUDGES = ["합격", "불합격", "보류"] as const;

export const isNumeric = (it: Pick<SelfItem, "judge_kind">) => (it.judge_kind ?? "").trim() === "N";

/** 수치 항목의 범위 판정(서버 `item_auto_judge`와 같다). 범위가 없거나 값이 숫자가 아니면 null */
export function autoJudge(it: Pick<SelfItem, "judge_kind" | "lower_limit" | "upper_limit">, value: string): "합격" | "불합격" | null {
  if (!isNumeric(it)) return null;
  const v = num(value);
  const lo = num(it.lower_limit);
  const hi = num(it.upper_limit);
  if (v === null || (lo === null && hi === null)) return null;
  if (lo !== null && v < lo) return "불합격";
  if (hi !== null && v > hi) return "불합격";
  return "합격";
}
/** 범위 밖이면 빨강으로 보인다 */
export const outOfRange = (it: SelfItem, value: string) => autoJudge(it, value) === "불합격";
/** 사람이 고른 판정이 있으면 그것, 없으면 범위로 미리 채운 값 */
export const effectiveJudge = (it: SelfItem, row: RowState) => row.judge || autoJudge(it, row.value) || "";

/** 기준 글 "기준 10 · 9.5 ~ 10.5 mm" / 합부 항목은 "합부" */
export function rangeText(it: Pick<SelfItem, "judge_kind" | "std_value" | "lower_limit" | "upper_limit" | "unit_name">): string {
  if (!isNumeric(it)) return "합부";
  const lo = num(it.lower_limit);
  const hi = num(it.upper_limit);
  const parts: string[] = [];
  if (it.std_value !== null && it.std_value !== undefined && String(it.std_value) !== "") parts.push(`기준 ${it.std_value}`);
  if (lo !== null || hi !== null) parts.push(`${lo !== null ? it.lower_limit : ""} ~ ${hi !== null ? it.upper_limit : ""}`);
  const unit = it.unit_name ? ` ${it.unit_name}` : "";
  return parts.length ? `${parts.join(" · ")}${unit}` : `수치${unit}`;
}

/** 서버 항목 + 작성 중 기록 → 화면 줄 상태. 작성 중 기록의 값이 우선, 없으면 서버 기본값(용접부 육안의 합격 등) */
export function initRows(items: SelfItem[], draft: SelfDraft | null): Record<number, RowState> {
  const out: Record<number, RowState> = {};
  for (const it of items) {
    const d = draft?.items.find((x) => x.insp_item_seq === it.insp_item_seq);
    out[it.insp_item_seq] = d
      ? { value: d.result_value ?? "", judge: d.item_judge_name ?? "", note: d.note ?? "" }
      : { value: it.result_value ?? "", judge: it.item_judge ?? "", note: it.note ?? "" };
  }
  return out;
}
/** 저장된 항목 줄을 화면에 옮길 때 값 말고는 그대로 둔다 */
export const setRow = (rows: Record<number, RowState>, seq: number, patch: Partial<RowState>): Record<number, RowState> =>
  ({ ...rows, [seq]: { ...(rows[seq] ?? EMPTY_ROW), ...patch } });

/** 필수인데 판정이 없는 항목 이름 (확정을 막는다 — 서버 `item_missing`과 같은 뜻) */
export function missingRequired(items: SelfItem[], rows: Record<number, RowState>): string[] {
  return items.filter((it) => it.is_required && !effectiveJudge(it, rows[it.insp_item_seq] ?? EMPTY_ROW)).map((it) => it.insp_item_name);
}
/** 판정이 있는(= 보낼 수 있는) 항목 수 */
export const filledCount = (items: SelfItem[], rows: Record<number, RowState>) =>
  items.filter((it) => effectiveJudge(it, rows[it.insp_item_seq] ?? EMPTY_ROW)).length;
/** 수치 항목에 숫자가 아닌 글이 들어 있는 항목 이름 */
export const badNumbers = (items: SelfItem[], rows: Record<number, RowState>) =>
  items.filter((it) => isNumeric(it) && (rows[it.insp_item_seq]?.value ?? "") !== "" && num(rows[it.insp_item_seq]?.value) === null).map((it) => it.insp_item_name);

export interface BtnView { enabled: boolean; reason: string }
export interface SelfButtons { save: BtnView; confirm: BtnView }
/**
 * [임시 저장]·[확정]이 눌리는 조건. 저장 권한·열린 실적은 서버가 준 `can_save`·`block_message`로 본다(자주 = `QI.SELF` + 열린 실적에 든 사람).
 * 확정은 필수 항목이 모두 있고 쓴 계측기가 모두 유효해야 한다(7.5절).
 */
export function selfButtons(a: {
  canSave: boolean; blockMessage: string | null; busy: boolean; items: SelfItem[]; rows: Record<number, RowState>; gauges: GaugeEntry[]; hasFunc: boolean;
}): SelfButtons {
  const base = (() => {
    if (!a.hasFunc) return "이 검사를 입력할 기능이 없습니다.";
    if (!a.canSave) return a.blockMessage ?? "저장할 수 없습니다.";
    if (a.busy) return "처리 중입니다.";
    const bad = badNumbers(a.items, a.rows);
    if (bad.length) return `측정값은 숫자입니다 — ${bad.join(", ")}`;
    if (a.gauges.some(gaugeBlocks)) return "무효 계측기가 있습니다. 계측기를 빼거나 바꾸십시오.";
    if (filledCount(a.items, a.rows) === 0) return "항목판정을 하나 이상 넣으십시오.";
    return "";
  })();
  if (base) return { save: { enabled: false, reason: base }, confirm: { enabled: false, reason: base } };
  const miss = missingRequired(a.items, a.rows);
  return {
    save: { enabled: true, reason: "" },
    confirm: miss.length ? { enabled: false, reason: `필수 항목 판정이 빠졌습니다 — ${miss.join(", ")}` } : { enabled: true, reason: "" },
  };
}

/** `POST inspections` 본문. 판정이 있는 항목만 싣는다(서버는 보낸 항목 줄 전체를 그 기록의 항목으로 바꾼다) */
export function buildSelfBody(a: { insp_seq?: number | null; wo_seq: number; mode: string; stage: string; items: SelfItem[]; rows: Record<number, RowState>; gauges: GaugeEntry[]; remark: string }): SelfBody {
  const items: SelfBody["items"] = [];
  for (const it of a.items) {
    const r = a.rows[it.insp_item_seq] ?? EMPTY_ROW;
    const j = effectiveJudge(it, r);
    if (!j) continue;
    const row: SelfBody["items"][number] = { insp_item_seq: it.insp_item_seq, item_judge: j };
    if (r.value.trim()) row.result_value = r.value.trim();
    if (r.note.trim()) row.note = r.note.trim();
    items.push(row);
  }
  const body: SelfBody = { items, gauges: a.gauges.map((g, i) => ({ gauge_no: g.gauge_no, use_role: g.use_role ?? `계측기 ${i + 1}` })) };
  if (a.insp_seq) body.insp_seq = a.insp_seq;
  else { body.wo_seq = a.wo_seq; body.mode = a.mode; body.stage = a.stage; }
  if (a.remark.trim()) body.remark = a.remark.trim();
  return body;
}

/** 확정 뒤 불합격이면 P05-07을 연다(5.3절 규칙 ②) */
export const isRejected = (judgeName: string | null | undefined) => judgeName === "불합격";

// ---------------------------------------------------------------- P05-04 비파괴검사 패널

/** 머리 줄 "판정 30/60 · 불합격 1 · 재검사 대기 1" */
export function ndeHeadText(h: Pick<NdeHead, "judged" | "total" | "fail_cnt" | "retest_wait">): string {
  const parts = [`판정 ${h.judged}/${h.total}`];
  if (h.fail_cnt > 0) parts.push(`불합격 ${h.fail_cnt}`);
  if (h.retest_wait > 0) parts.push(`재검사 대기 ${h.retest_wait}`);
  return parts.join(" · ");
}
/** 묶음 판독 수 글 "합격 3 · 불합격 1 · 미판독 2" (0인 것은 뺀다) */
export function countsText(c: NdeCounts | null | undefined): string {
  if (!c) return "";
  return ["합격", "불합격", "보류", "면제", "미판독"].filter((k) => (c[k] ?? 0) > 0).map((k) => `${k} ${c[k]}`).join(" · ");
}
/** 이음 한 줄의 차수 글 "R0" */
export const revText = (r: number | null | undefined) => `R${r ?? 0}`;
/** 대상·묶음 이음을 가리키는 키 */
export const jointKey = (j: { joint_seq: number; repair_rev: number | null }) => `${j.joint_seq}:${j.repair_rev ?? 0}`;

export const isDraftBatch = (h: Pick<NdeBatchHead, "status_name"> | null | undefined) => !!h && h.status_name !== "확정" && h.status_name !== "취소";

export interface NdeButtons { std_doc: BtnView; new_batch: BtnView; shoot: BtnView; read: BtnView; confirm: BtnView; ncr: BtnView }
/**
 * 패널 버튼. 서버가 준 `buttons`를 바탕으로 기능이 없는 사람에게는 숨긴다(`show`). 촬영 = `QI.NDE.SHOOT`, 판독·확정 = `QI.NDE.READ`,
 * 새 묶음 = 둘 중 하나. [촬영 기록]·[판독]은 묶음(작성 중)을 골랐을 때만, [묶음 확정]은 모든 이음이 판독됐을 때만 눌린다(7.7절).
 */
export function ndeButtons(
  b: { std_doc: { enabled: boolean }; new_batch: { enabled: boolean }; shoot: { enabled: boolean; reason?: string | null }; read: { enabled: boolean; reason?: string | null }; confirm: { enabled: boolean }; ncr: { enabled: boolean } },
  funcs: string[], batch: NdeBatch | null,
): Record<keyof NdeButtons, BtnView & { show: boolean }> {
  const canShoot = funcs.includes("QI.NDE.SHOOT");
  const canRead = funcs.includes("QI.NDE.READ");
  const draft = isDraftBatch(batch?.head);
  const unread = batch?.head.counts?.미판독 ?? 0;
  const hasJoints = (batch?.joints.length ?? 0) > 0;
  const v = (show: boolean, enabled: boolean, reason?: string | null) => ({ show, enabled: show && enabled, reason: enabled ? "" : reason ?? "" });
  return {
    std_doc: v(true, b.std_doc.enabled, "검사기준서가 없습니다."),
    new_batch: v(canShoot || canRead, b.new_batch.enabled, "검사할 이음이 없거나 기능이 없습니다."),
    shoot: v(canShoot, b.shoot.enabled && draft && hasJoints, !b.shoot.enabled ? b.shoot.reason : "작성 중인 묶음을 고르십시오."),
    read: v(canRead, b.read.enabled && draft && hasJoints, !b.read.enabled ? b.read.reason : "작성 중인 묶음을 고르십시오."),
    confirm: v(canRead, b.confirm.enabled && draft && hasJoints && unread === 0, !draft ? "작성 중인 묶음이 아닙니다." : unread > 0 ? `미판독 이음 ${unread}개 — 모두 판독한 뒤 확정합니다.` : "확정할 수 없습니다."),
    ncr: v(true, b.ncr.enabled, "불합격 이음을 고르십시오."),
  };
}

/** [검사 묶음 새로] 입력 점검 */
export function batchError(a: { methodSeq: number | null; picked: number; all: boolean; extent: string }): string {
  if (!a.methodSeq) return "방법을 고르십시오.";
  if (!a.all && a.picked === 0) return "대상 이음을 하나 이상 고르십시오.";
  if (a.extent.trim()) {
    const e = num(a.extent);
    if (e === null || e <= 0 || e > 100) return "범위(%)는 1~100입니다.";
  }
  return "";
}
/** `POST nde/batches` 본문 */
export function buildBatchBody(a: {
  woSeq: number; methodSeq: number; targets: NdeTarget[]; picked: string[]; all: boolean; std_text: string; technique: string; gauge_no: string; media_kind: string; extent: string;
}): BatchBody {
  const b: BatchBody = { wo_seq: a.woSeq, insp_item_seq: a.methodSeq };
  if (a.all) b.all = true;
  else b.joints = a.targets.filter((t) => a.picked.includes(jointKey(t))).map((t) => ({ joint_seq: t.joint_seq, repair_rev: t.repair_rev }));
  if (a.std_text.trim()) b.std_text = a.std_text.trim();
  if (a.technique.trim()) b.technique = a.technique.trim();
  if (a.gauge_no.trim()) b.gauge_no = normGaugeNo(a.gauge_no);
  if (a.media_kind) b.media_kind = a.media_kind;
  const e = num(a.extent);
  if (e !== null) b.extent_pct = e;
  return b;
}

/** 촬영 한 줄 입력 점검 — 필름·영상 번호★ */
export const shotError = (media_no: string) => (media_no.trim() ? "" : "필름·영상 번호를 넣으십시오. (여러 장은 쉼표로)");
export function buildShotRow(j: Pick<NdeJointRow, "joint_seq" | "repair_rev">, a: { media_no: string; media_cnt: string; shot_at: string }): ShotRow {
  const r: ShotRow = { joint_seq: j.joint_seq, repair_rev: j.repair_rev, media_no: a.media_no.trim() };
  const c = num(a.media_cnt);
  if (c !== null && c > 0) r.media_cnt = Math.floor(c);
  else if (a.media_no.trim()) r.media_cnt = a.media_no.split(",").filter((x) => x.trim()).length;
  if (a.shot_at) r.shot_at = fromLocalInput(a.shot_at);
  return r;
}

// ---------------------------------------------------------------- P05-05 이음 판독

export const READ_JUDGES = ["합격", "불합격", "보류"] as const;
/** 범위가 100% 미만인 묶음에서만 뽑히지 않은 이음을 `면제`로 둘 수 있다(7.7절) */
export const readJudgesFor = (extentPct: number | string | null | undefined): string[] => {
  const e = num(extentPct);
  return e !== null && e < 100 ? [...READ_JUDGES, "면제"] : [...READ_JUDGES];
};
export interface ReadDraft { judge: string; defect_type_cd: string; ind_location: string; ind_size_mm: string; ind_cnt: string; note: string }
export const EMPTY_READ: ReadDraft = { judge: "", defect_type_cd: "", ind_location: "", ind_size_mm: "", ind_cnt: "", note: "" };
/** 판독 줄 → 화면 입력값 (이미 판독한 이음은 그 값) */
export const readDraftOf = (r: NdeJointRow): ReadDraft => ({
  judge: r.judge_name && r.judge_name !== "미판독" ? r.judge_name : "", defect_type_cd: "", ind_location: r.ind_location ?? "",
  ind_size_mm: r.ind_size_mm === null || r.ind_size_mm === undefined ? "" : String(r.ind_size_mm), ind_cnt: r.ind_cnt ? String(r.ind_cnt) : "", note: r.note ?? "",
});
/** 판독 저장 점검: 판정★, 불합격이면 불량유형★ */
export function readError(d: ReadDraft, hasDefectType: boolean): string {
  if (!d.judge) return "판독결과를 고르십시오.";
  if (d.judge === "불합격" && !d.defect_type_cd && !hasDefectType) return "불합격이면 불량유형을 고르십시오.";
  if (d.ind_size_mm.trim() && num(d.ind_size_mm) === null) return "지시 크기는 숫자(mm)입니다.";
  if (d.ind_cnt.trim() && num(d.ind_cnt) === null) return "지시 수는 숫자입니다.";
  return "";
}
export function buildReadRow(j: Pick<NdeJointRow, "joint_seq" | "repair_rev">, d: ReadDraft): ReadRow {
  const r: ReadRow = { joint_seq: j.joint_seq, repair_rev: j.repair_rev, judge: d.judge };
  if (d.judge === "불합격" && d.defect_type_cd) r.defect_type_cd = d.defect_type_cd;
  if (d.ind_location.trim()) r.ind_location = d.ind_location.trim();
  if (d.ind_size_mm.trim()) r.ind_size_mm = d.ind_size_mm.trim();
  const c = num(d.ind_cnt);
  if (c !== null) r.ind_cnt = Math.floor(c);
  if (d.note.trim()) r.note = d.note.trim();
  return r;
}
/** 판독 자격 안내 글 */
export function readerLine(r: { ok: boolean; level_name: string | null; cert_no: string | null; valid_to: string | null; eye_next_date: string | null; message: string | null } | null): string {
  if (!r) return "판독 자격 정보가 없습니다.";
  const base = [r.level_name, r.cert_no ? `인증 ${r.cert_no}` : "", r.valid_to ? `유효 ~${r.valid_to}` : "", r.eye_next_date ? `시력검사 다음 ${r.eye_next_date}` : ""].filter(Boolean).join(" · ");
  return r.ok ? base : `판독 자격 없음${r.message ? ` — ${r.message}` : ""}${base ? ` (${base})` : ""}`;
}
/** 다음 판독 안 된 이음(지금 이음 다음부터, 없으면 처음부터) */
export function nextUnread(joints: NdeJointRow[], cur: { joint_seq: number; repair_rev: number | null }): NdeJointRow | null {
  const unread = (j: NdeJointRow) => !j.judge_name || j.judge_name === "미판독";
  const i = joints.findIndex((j) => j.joint_seq === cur.joint_seq && j.repair_rev === cur.repair_rev);
  const after = joints.slice(i + 1).find(unread);
  return after ?? joints.find((j) => unread(j) && !(j.joint_seq === cur.joint_seq && j.repair_rev === cur.repair_rev)) ?? null;
}

// ---------------------------------------------------------------- P05-06 수압시험

/** 시험 압력 = 설계압력 × 계수 (소수 둘째 자리). 숫자가 아니면 "" */
export function calcTestMpa(mawp: string, factor: string): string {
  const m = num(mawp);
  const f = num(factor);
  return m === null || f === null ? "" : fix(m * f, 2);
}
/** 눈금 비율(%) = 시험 압력 ÷ 최대 눈금. 계산 못 하면 null */
export function gaugeRatioPct(testMpa: string | number | null | undefined, maxScale: string | number | null | undefined): number | null {
  const t = num(testMpa);
  const m = num(maxScale);
  return t === null || m === null || m <= 0 ? null : Math.round((t / m) * 1000) / 10;
}
/** 비율이 설정 범위 밖이면 경고 글(막지 않는다) */
export function ratioWarn(ratio: number | null, minPct: string | number, maxPct: string | number): string {
  const lo = num(minPct);
  const hi = num(maxPct);
  if (ratio === null) return "";
  if ((lo !== null && ratio < lo) || (hi !== null && ratio > hi)) return `압력계 눈금 범위 확인 — 눈금 비율 ${ratio}%`;
  return "";
}
/** 유지 경과 분 (끝이 없으면 지금까지) */
export function holdElapsed(from: string | null | undefined, to: string | null | undefined, now: string | null | undefined): number | null {
  if (!from) return null;
  const a = new Date(from).getTime();
  const b = new Date(to ?? now ?? "").getTime();
  if (Number.isNaN(a) || Number.isNaN(b) || b < a) return null;
  return Math.floor((b - a) / 60000);
}

export interface HydroDraft { mawp: string; factor: string; test: string; testReason: string; medium: string; temp: string; gauges: GaugeEntry[]; remark: string }
/** [저장] 점검 — 설계압력·매체·수온★, 압력계 수, 시험 압력을 고쳤으면 사유★ */
export function hydroSaveError(d: HydroDraft, gaugeCount: number): string {
  const m = num(d.mawp);
  if (m === null || m <= 0) return "설계압력(MAWP)을 넣으십시오.";
  if (!d.medium.trim()) return "매체를 고르십시오.";
  const t = num(d.temp);
  if (t === null || !Number.isInteger(t)) return "수온(°C)을 정수로 넣으십시오.";
  if (d.gauges.length < gaugeCount) return `압력계가 ${gaugeCount}개 이상 필요합니다. (지금 ${d.gauges.length}개)`;
  if (d.gauges.some(gaugeBlocks)) return "무효 압력계가 있습니다.";
  const calc = calcTestMpa(d.mawp, d.factor);
  if (d.test && calc && num(d.test) !== num(calc) && !d.testReason.trim()) return "시험 압력을 고쳤습니다. 사유를 넣으십시오.";
  return "";
}
export function buildHydroBody(d: HydroDraft, ctx: { insp_seq?: number | null; wo_seq: number }): HydroBody {
  const calc = calcTestMpa(d.mawp, d.factor);
  const b: HydroBody = {
    mawp_mpa: d.mawp.trim(), medium: d.medium.trim(), water_temp_c: Math.trunc(num(d.temp) ?? 0),
    gauges: d.gauges.map((g, i) => ({ gauge_no: g.gauge_no, use_role: g.use_role ?? `압력계 ${i + 1}` })),
  };
  if (ctx.insp_seq) b.insp_seq = ctx.insp_seq; else b.wo_seq = ctx.wo_seq;
  if (d.factor.trim()) b.factor = d.factor.trim();
  if (d.test.trim() && num(d.test) !== num(calc)) { b.test_mpa = d.test.trim(); b.test_mpa_reason = d.testReason.trim(); }
  if (d.remark.trim()) b.remark = d.remark.trim();
  return b;
}
/** 저장된 기록 → 입력 칸 */
export function hydroDraftOf(rec: HydroRecord | null, defaults: HydroView["defaults"]): HydroDraft {
  const h = rec?.head;
  return {
    mawp: h?.mawp_mpa ?? "", factor: h?.factor ?? defaults.factor, test: h?.test_mpa ?? "", testReason: h?.test_mpa_reason ?? "", medium: h?.medium ?? "물",
    temp: h?.water_temp_c !== null && h?.water_temp_c !== undefined ? String(h.water_temp_c) : "",
    gauges: (rec?.gauges ?? []).map((g) => ({
      gauge_no: g.gauge_no, use_role: g.use_role ?? undefined,
      info: { valid: g.valid_at_use !== false, gauge_name: null, calib_date: null, due_date: g.due_date_at_use, cert_no: null, message: g.valid_at_use === false ? "사용일에 무효" : "", block: g.valid_at_use === false },
    })),
    remark: (h?.remark as string | null | undefined) ?? "",
  };
}
/** 압력계 최대 눈금 (여러 개면 가장 작은 최대 눈금을 쓴다 — 가장 엄격한 비율) */
export function maxScaleOf(rec: HydroRecord | null): number | null {
  const v = (rec?.gauges ?? []).map((g) => num(g.range_max)).filter((x): x is number => x !== null);
  return v.length ? Math.min(...v) : null;
}

/** 승압 단계 입력 점검 — 압력★(양수) */
export function stepError(pressure: string): string {
  const p = num(pressure);
  return p === null || p < 0 ? "압력(MPa)을 숫자로 넣으십시오." : "";
}
export function buildStepBody(a: { at: string; pressure: string; g1: string; g2: string; note: string }) {
  const b: { at?: string; pressure_mpa: string; gauge1_mpa?: string; gauge2_mpa?: string; note?: string } = { pressure_mpa: a.pressure.trim() };
  if (a.at) b.at = fromLocalInput(a.at);
  if (a.g1.trim()) b.gauge1_mpa = a.g1.trim();
  if (a.g2.trim()) b.gauge2_mpa = a.g2.trim();
  if (a.note.trim()) b.note = a.note.trim();
  return b;
}
/** 두 계측기 지시 차가 큰 단계(표시만 한다 — 시험 압력의 2% 넘으면) */
export function gaugeGap(s: { gauge1_mpa: string | null; gauge2_mpa: string | null }): number | null {
  const a = num(s.gauge1_mpa);
  const b = num(s.gauge2_mpa);
  return a === null || b === null ? null : Math.round(Math.abs(a - b) * 100) / 100;
}

/** [누설 확인] 입력 점검 — 누설이면 위치★ */
export function leakError(leak: boolean | null, location: string, drop: string): string {
  if (leak === null) return "누설 유무를 고르십시오.";
  if (leak && !location.trim()) return "누설이면 누설 위치를 넣으십시오.";
  if (drop.trim() && num(drop) === null) return "압력 강하는 숫자(MPa)입니다.";
  return "";
}

/** [확정]이 눌리기 전에 모자란 것(서버가 다시 막는다 — 7.9절) */
export function hydroConfirmBlockers(rec: HydroRecord | null, gaugeCount: number): string[] {
  if (!rec) return ["수압 조건을 먼저 저장하십시오."];
  const h = rec.head;
  const out: string[] = [];
  if (rec.gauges.length < gaugeCount) out.push(blockText("QI_GAUGE_COUNT"));
  if (rec.gauges.some((g) => g.valid_at_use === false)) out.push(blockText("QI_GAUGE_INVALID"));
  if (!h.hold_from || !h.hold_to) out.push(blockText("QI_HOLD_OPEN"));
  else if (h.min_hold !== null && h.hold_min !== null && h.hold_min < h.min_hold) out.push(`${blockText("QI_HOLD_SHORT")} (유지 ${h.hold_min}분 < 최소 ${h.min_hold}분)`);
  if (h.leak_yn === null || h.leak_yn === undefined) out.push(blockText("QI_LEAK_UNCHECKED"));
  return out;
}
/** 승압 단계 글 "5.0 → 10.0 → 19.8 MPa" */
export const stepsText = (steps: { pressure_mpa: string | null }[]) => (steps.length ? `${steps.map((s) => s.pressure_mpa ?? "?").join(" → ")} MPa` : "");

/** 확정 응답에서 사용자에게 보일 경고(막지 않는 것) */
export const warnLines = (w: string[] | undefined | null) => (w ?? []).filter((x, i, a) => !!x && a.indexOf(x) === i);

/** 수압 패널 버튼: 서버의 `buttons` + 기능 `QI.HYDRO` */
export function hydroButtons(v: HydroView, funcs: string[]): Record<"save" | "step" | "hold_start" | "hold_end" | "leak" | "attach" | "confirm", BtnView & { show: boolean }> {
  const can = funcs.includes("QI.HYDRO");
  const rec = v.record;
  const open = !!rec?.head.hold_from && !rec.head.hold_to;
  const b = v.buttons;
  const mk = (k: "save" | "step" | "hold_start" | "hold_end" | "leak" | "attach" | "confirm", extra = true, why = "") => ({
    show: can, enabled: can && b[k].enabled && extra, reason: b[k].enabled ? (extra ? "" : why) : b[k].reason ?? "",
  });
  return {
    save: mk("save"), step: mk("step"), hold_start: mk("hold_start", !open, "유지가 이미 시작됐습니다."),
    hold_end: mk("hold_end", open, "유지 시작 먼저"), leak: mk("leak"), attach: mk("attach"),
    confirm: mk("confirm", hydroConfirmBlockers(rec, v.defaults.gauge_count).length === 0, hydroConfirmBlockers(rec, v.defaults.gauge_count)[0] ?? ""),
  };
}

// ---------------------------------------------------------------- AI 선판독 (AI 09 5.2·5.3절)

/** 이음 목록 정렬. `number`는 이음번호(기본), `ai`는 [선판독 순]: 흔적있음 → 확인불가(와 결과 없음) → 흔적없음, 같으면 이음번호 순 */
export type NdeSort = "number" | "ai";
export function sortNdeJoints<T extends { joint_no: string; repair_rev: number | null; ai_rank?: number }>(joints: T[], by: NdeSort): T[] {
  const byNo = (a: T, b: T) => a.joint_no.localeCompare(b.joint_no) || (a.repair_rev ?? 0) - (b.repair_rev ?? 0);
  return [...joints].sort(by === "ai" ? (a, b) => (a.ai_rank ?? 1) - (b.ai_rank ?? 1) || byNo(a, b) : byNo);
}

/** 선판독 칸 글: 영상이 없으면 `—` */
export const aiCellText = (j: Pick<NdeJointRow, "ai_text">) => j.ai_text || "—";

/** 영상 위에 겹칠 흔적 상자. 서버의 좌표는 원본 영상 화소라 원본 크기로 나눠 비율(%)로 바꾼다 — 화면 크기가 달라도 같은 자리다. 원본 크기를 모르면 그리지 않는다 */
export interface BoxPct { left: number; top: number; width: number; height: number; label: string }
export function markBoxes(ai: Pick<AiImage, "marks" | "img_w" | "img_h"> | null | undefined): BoxPct[] {
  if (!ai || !ai.img_w || !ai.img_h) return [];
  const clamp = (v: number) => Math.max(0, Math.min(100, v));
  return ai.marks.map((m) => {
    const left = clamp((m.x / ai.img_w!) * 100);
    const top = clamp((m.y / ai.img_h!) * 100);
    return {
      left, top, width: clamp(((m.x + m.w) / ai.img_w!) * 100) - left, height: clamp(((m.y + m.h) / ai.img_h!) * 100) - top,
      label: `${m.kind ?? "흔적"}${m.score !== null && m.score !== undefined ? ` ${m.score.toFixed(2)}` : ""}`,
    };
  });
}

/** 영상 한 장의 선판독 한 줄 설명(상자 위가 아니라 영상 아래 글) */
export function aiLine(ai: Pick<AiImage, "status" | "reason" | "marks" | "film_score"> | null | undefined): string {
  if (!ai || !ai.status || ai.status === "대기") return "선판독 대기 중";
  if (ai.status === "흔적있음") return `AI 선판독: 흔적 ${ai.marks.length}곳${ai.film_score !== null ? ` · 점수 ${ai.film_score.toFixed(2)}` : ""}`;
  if (ai.status === "흔적없음") return "AI 선판독: 흔적 없음(참고용 — 판독은 직접 합니다)";
  if (ai.status === "꺼짐") return "선판독 없음(꺼짐)";
  return `선판독 없음(${ai.status}${ai.reason ? ` · ${ai.reason}` : ""})`;
}

/** 표시 상태: 처음 여는 영상은 끈 채로, 다시 열면 켠 채로(사용자가 누르면 바뀜) */
export const aiShowDefault = (ai: Pick<AiImage, "first_view"> | null | undefined) => !!ai && !ai.first_view;
