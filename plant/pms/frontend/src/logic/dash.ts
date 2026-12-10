// 대시보드(06-01·02·03)의 순수 계산: 어떤 대시보드인지, 카드 글자, 증감 표시, Drill-Through 목표.
// 목표의 모양은 백엔드 `rp/screens/s0601~s0603.py` 머리 주석의 Drill-Through 표가 정답이다. 주석과 코드(조건 칸 이름)가 다른 곳은 코드를 따른다.
import type { Json } from "@plant/ui";
import { fmtDay, parseDay } from "./timeline";
import type { ScreenTarget } from "./target";

export type DashKind = "overview" | "project" | "personal";

/** 화면 ID로 구분하고, 모르는 ID면 머리에 든 칸으로 짐작한다. */
export function dashKind(programId: string, head: Json | null | undefined): DashKind {
  if (programId === "06-01") return "overview";
  if (programId === "06-02") return "project";
  if (programId === "06-03") return "personal";
  if (head && "my_task" in head) return "personal";
  if (head && "pjt_name" in head) return "project";
  return "overview";
}

/** 카드 값: `null`(권한으로 가림)은 `***`, 값이 없으면 `-`, 숫자는 천 단위 쉼표. */
export function cardText(v: unknown): string {
  if (v === null) return "***";
  if (v === undefined || v === "") return "-";
  if (typeof v === "number") return Number.isFinite(v) ? v.toLocaleString("ko-KR") : "-";
  return String(v);
}

/** 퍼센트 값 표시(소수 한 자리, 없으면 `-`). */
export const pctText = (v: unknown, digits = 1): string => (typeof v === "number" && Number.isFinite(v) ? `${v.toFixed(digits)}%` : "-");

export type Polarity = "up-good" | "up-bad" | "neutral";
export interface DeltaView { arrow: string; tone: "good" | "bad" | "flat" | "none"; }

/** 지난달 대비 증감: 화살표와 색의 뜻. `up-bad`는 늘면 나쁜 쪽(지연), `neutral`은 색을 주지 않는다. 값이 없으면 `none`(화살표 없음). */
export function deltaView(delta: unknown, polarity: Polarity = "neutral"): DeltaView {
  if (typeof delta !== "number" || !Number.isFinite(delta)) return { arrow: "", tone: "none" };
  if (delta === 0) return { arrow: "–", tone: "flat" };
  const up = delta > 0;
  const tone = polarity === "neutral" ? "flat" : (up === (polarity === "up-good") ? "good" : "bad");
  return { arrow: up ? "▲" : "▼", tone };
}

// ---------------------------------------------------------------- Drill-Through

const isObj = (v: unknown): v is Json => typeof v === "object" && v !== null && !Array.isArray(v);

/** `head.drill`에서 `path`를 따라가 `{program_id, cond}`를 목표로 바꾼다. 없거나 모양이 다르면 null. */
export function drillTarget(drill: unknown, ...path: string[]): ScreenTarget | null {
  let cur: unknown = drill;
  for (const k of path) { if (!isObj(cur)) return null; cur = cur[k]; }
  if (!isObj(cur) || typeof cur.program_id !== "string" || !cur.program_id) return null;
  return { programId: cur.program_id, cond: isObj(cur.cond) ? cur.cond : {} };
}

const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : typeof v === "string" && v !== "" && Number.isFinite(Number(v)) ? Number(v) : null);

/** 행에 든 `pjt_seq`로 프로젝트 대시보드(06-02)를 연다. */
export function projectTarget(row: Json | null | undefined): ScreenTarget | null {
  const p = num(row?.pjt_seq);
  return p == null ? null : { programId: "06-02", cond: { pjt_seq: p } };
}

/** `YYYYMM` → 그 달 마지막 날 `YYYY-MM-DD`. 모양이 틀리면 null. */
export function monthEnd(ym: unknown): string | null {
  if (typeof ym !== "string" || !/^\d{6}$/.test(ym)) return null;
  const y = Number(ym.slice(0, 4)), m = Number(ym.slice(4));
  if (m < 1 || m > 12) return null;
  return fmtDay(parseDay(`${ym.slice(0, 4)}-${ym.slice(4)}-01`) + new Date(Date.UTC(y, m, 0)).getUTCDate() - 1);
}

/** 차트·도넛 줄의 키(`wait`·`running`·`delay`·`done`) → `head.drill`의 상태 카드 키 */
export const STATUS_DRILL: Record<string, string> = { wait: "st_ready", running: "st_running", delay: "st_delay", done: "st_closed" };

/** 구역 D 막대 조각: 06-12 `{view: "all", base_date: 그 달 말, status_cd}`. 상태 코드는 카드의 drill이 가진 값을 쓴다(홀드는 카드가 없어 null). */
export function monthSegmentTarget(drill: unknown, ym: unknown, seriesKey: string): ScreenTarget | null {
  const end = monthEnd(ym);
  const card = STATUS_DRILL[seriesKey];
  const status = card ? drillTarget(drill, card)?.cond?.status_cd : undefined;
  if (!end || status === undefined || status === null) return null;
  return { programId: "06-12", cond: { view: "all", base_date: end, status_cd: status } };
}

/** 구역 E 도넛 조각: 02-01 `{status_cd}`(카드와 같은 조건). 홀드는 카드가 없어 코드를 몰라 null. */
export function donutSliceTarget(drill: unknown, seriesKey: string): ScreenTarget | null {
  const card = STATUS_DRILL[seriesKey];
  return card ? drillTarget(drill, card) : null;
}

/** 구역 I 점: 05-10(납기 준수율 관리). 05-10에는 `ym` 조건이 없고 기준 기간(`base_from`~`base_to`)이 있어 그 달 전체로 채운다. */
export function otdPointTarget(ym: unknown): ScreenTarget | null {
  const end = monthEnd(ym);
  return end ? { programId: "05-10", cond: { base_from: `${end.slice(0, 7)}-01`, base_to: end } } : null;
}

/** 구역 F 주의 리스크 줄: 04-10 `{pjt_seq}` (전사 리스크 04-12는 2차) */
export function riskRowTarget(row: Json): ScreenTarget | null {
  const p = num(row.pjt_seq);
  return p == null ? null : { programId: "04-10", cond: { pjt_seq: p } };
}
/** 구역 G 목록 줄: 04-01 `{pjt_seq}` */
export function gateRowTarget(row: Json): ScreenTarget | null {
  const p = num(row.pjt_seq);
  return p == null ? null : { programId: "04-01", cond: { pjt_seq: p } };
}

// ---- 06-02
/** 구역 C: 작업 상태 도넛 조각 → 02-06 `{pjt_seq, status_cd}`. 코드는 `drill.task_status[라벨]`이 준다. */
export function taskStatusTarget(drill: unknown, label: string): ScreenTarget | null {
  return drillTarget(drill, "task_status", label);
}
/** 구역 D: 이슈 도넛 조각 → 04-08 `{pjt_seq, status_cd|type_cd}`(탭에 따라). */
export function issueSliceTarget(pjtSeq: unknown, codeCd: unknown, by: "status" | "type"): ScreenTarget | null {
  const p = num(pjtSeq);
  if (p == null || typeof codeCd !== "string" || !codeCd) return null;
  return { programId: "04-08", cond: { pjt_seq: p, [by === "status" ? "status_cd" : "type_cd"]: codeCd } };
}
/** 구역 E: 작업 막대 → 02-07 키 `{task_seq, mode: "view"}`. 작업 줄이 아니면 null. */
export function taskDetailTarget(row: Json): ScreenTarget | null {
  const t = num(row.task_seq);
  return t == null ? null : { programId: "02-07", key: { task_seq: t, mode: "view" } };
}
/** 구역 G: 호기 줄 → 05-02 키 `{unit_seq}` */
export function unitTarget(row: Json): ScreenTarget | null {
  const u = num(row.unit_seq);
  return u == null ? null : { programId: "05-02", key: { unit_seq: u } };
}
/** 구역 F 점: 02-11(변경계획 비교). 02-11에는 날짜 조건이 없어 프로젝트만 채워 연다. */
export function scurveTarget(drill: unknown, pjtSeq: unknown): ScreenTarget | null {
  return drillTarget(drill, "scurve") ?? (num(pjtSeq) == null ? null : { programId: "02-11", cond: { pjt_seq: num(pjtSeq) } });
}

// ---- 06-03
/** `Over-run 등록` 버튼: 03-01에서 그 작업의 프로젝트를 골라 연다. 03-01에는 작업 키 조건이 없어 프로젝트까지만 채운다. */
export function overrunTarget(drill: unknown, row: Json): ScreenTarget | null {
  const base = drillTarget(drill, "overrun");
  const p = num(row.pjt_seq);
  return base ? { ...base, cond: p == null ? base.cond : { ...base.cond, pjt_seq: p } } : null;
}
/** 예정작업 줄 → 03-01 `{pjt_seq}` */
export function planTaskTarget(row: Json): ScreenTarget | null {
  const p = num(row.pjt_seq);
  return p == null ? null : { programId: "03-01", cond: { pjt_seq: p } };
}

// ---------------------------------------------------------------- 목록 칸 글자

/** 목록 칸의 글자: 열의 `type`대로 고친다(`rate`는 퍼센트 값 한 자리, `qty`는 최대 한 자리). 값이 없으면 빈 글자. */
export function cellText(type: string | undefined, v: unknown): string {
  if (v === null || v === undefined) return "";
  const n = typeof v === "number" ? v : typeof v === "string" && v.trim() !== "" ? Number(v) : NaN;
  switch (type) {
    case "int": case "amount": return Number.isFinite(n) ? Math.round(n).toLocaleString("ko-KR") : String(v);
    case "qty": return Number.isFinite(n) ? n.toLocaleString("ko-KR", { maximumFractionDigits: 1 }) : String(v);
    case "rate": return Number.isFinite(n) ? `${(Math.round(n * 10) / 10).toFixed(1)}%` : String(v);
    case "date": return String(v).slice(0, 10);
    case "datetime": return String(v).replace("T", " ").slice(0, 16);
    case "yyyymm": return /^\d{6}$/.test(String(v)) ? `${String(v).slice(0, 4)}-${String(v).slice(4)}` : String(v);
    case "check": return v === true || v === "true" ? "Y" : "";
    default: return String(v);
  }
}
const NUMERIC = new Set(["int", "qty", "price", "amount", "rate"]);
export const isNumericCol = (type: string | undefined): boolean => !!type && NUMERIC.has(type);
