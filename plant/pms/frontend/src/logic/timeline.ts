// 간트·배정 타임라인이 같이 쓰는 날짜 눈금 계산. 날짜는 UTC 기준 "일 번호"(1970-01-01이 0)로 바꿔 계산한다(서머타임 영향 없음).

export type Scale = "일" | "주" | "월" | "분기" | "년";
export const SCALES: Scale[] = ["일", "주", "월", "분기", "년"];
/** 눈금 단위별로 하루가 차지하는 화면 픽셀 */
export const PX_PER_DAY: Record<Scale, number> = { 일: 22, 주: 7, 월: 2.4, 분기: 0.8, 년: 0.26 };

const MS = 86_400_000;
export const parseDay = (s: string): number => {
  const [y, m, d] = s.slice(0, 10).split("-").map(Number);
  return Math.round(Date.UTC(y!, (m ?? 1) - 1, d ?? 1) / MS);
};
export const fmtDay = (n: number): string => new Date(n * MS).toISOString().slice(0, 10);
export const addDays = (s: string, n: number): string => fmtDay(parseDay(s) + n);
export const isDate = (v: unknown): v is string => typeof v === "string" && /^\d{4}-\d{2}-\d{2}/.test(v);

export interface Axis { start: number; end: number; px: number }

/** 날짜 목록을 덮는 축(앞뒤 여백 일수 포함). 날짜가 하나도 없으면 오늘 앞뒤 30일. */
export function axisFor(dates: unknown[], scale: Scale, today: string, padDays = 3): Axis {
  const ds = dates.filter(isDate).map(parseDay);
  const t = parseDay(today);
  const lo = ds.length ? Math.min(...ds) : t - 30;
  const hi = ds.length ? Math.max(...ds) : t + 30;
  return { start: lo - padDays, end: hi + padDays, px: PX_PER_DAY[scale] };
}

export const axisWidth = (a: Axis) => Math.ceil((a.end - a.start + 1) * a.px);
export const xOfDay = (a: Axis, day: number) => (day - a.start) * a.px;
export const xOfDate = (a: Axis, s: string) => xOfDay(a, parseDay(s));

/** 막대의 x와 너비. `to`가 든 날까지 칠하므로 너비는 (to-from+1)일. 축 밖은 잘라 내고, 전부 밖이면 null. 너비는 최소 3px. */
export function barRect(a: Axis, from: string, to: string): { x: number; w: number } | null {
  let f = parseDay(from), t = parseDay(to);
  if (t < f) [f, t] = [t, f];
  if (t < a.start || f > a.end) return null;
  f = Math.max(f, a.start); t = Math.min(t, a.end);
  return { x: xOfDay(a, f), w: Math.max(3, (t - f + 1) * a.px) };
}

export interface Seg { from: number; to: number; label: string }
type Unit = "day" | "week" | "month" | "quarter" | "year";

const utc = (n: number) => new Date(n * MS);
const dayOf = (y: number, m: number, d = 1) => Math.round(Date.UTC(y, m, d) / MS);

/** 축 안을 `unit` 칸으로 나눈다. 칸의 `to`는 다음 칸의 시작(배타). 첫·끝 칸은 축에 맞춰 자른다. */
export function segments(a: Axis, unit: Unit): Seg[] {
  const out: Seg[] = [];
  const push = (from: number, to: number, label: string) => {
    const f = Math.max(from, a.start), t = Math.min(to, a.end + 1);
    if (t > f) out.push({ from: f, to: t, label });
  };
  if (unit === "day") {
    for (let d = a.start; d <= a.end; d++) push(d, d + 1, String(utc(d).getUTCDate()));
  } else if (unit === "week") {
    // 월요일 시작. 1970-01-01은 목요일이라 (day + 3) % 7 === 0 이 월요일이다.
    let d = a.start - (((a.start + 3) % 7) + 7) % 7;
    for (; d <= a.end; d += 7) push(d, d + 7, fmtDay(d).slice(5));
  } else if (unit === "month") {
    const s = utc(a.start);
    let y = s.getUTCFullYear(), m = s.getUTCMonth();
    for (let d = dayOf(y, m); d <= a.end; ) { const next = m === 11 ? dayOf(y + 1, 0) : dayOf(y, m + 1); push(d, next, `${m + 1}월`); d = next; if (m === 11) { y++; m = 0; } else m++; }
  } else if (unit === "quarter") {
    const s = utc(a.start);
    let y = s.getUTCFullYear(), q = Math.floor(s.getUTCMonth() / 3);
    for (let d = dayOf(y, q * 3); d <= a.end; ) { const nq = q === 3 ? 0 : q + 1, ny = q === 3 ? y + 1 : y; const next = dayOf(ny, nq * 3); push(d, next, `${y} ${q + 1}분기`); d = next; y = ny; q = nq; }
  } else {
    let y = utc(a.start).getUTCFullYear();
    for (let d = dayOf(y, 0); d <= a.end; y++) { const next = dayOf(y + 1, 0); push(d, next, `${y}`); d = next; }
  }
  return out;
}

/** 눈금 머리: 위 줄(큰 단위)과 아래 줄(작은 단위). 년 눈금은 위 줄이 없다. */
export function headerRows(a: Axis, scale: Scale): { top: Seg[]; bottom: Seg[] } {
  switch (scale) {
    case "일": return { top: segments(a, "month").map((s) => ({ ...s, label: `${utc(s.from).getUTCFullYear()}-${String(utc(s.from).getUTCMonth() + 1).padStart(2, "0")}` })), bottom: segments(a, "day") };
    case "주": return { top: segments(a, "month").map((s) => ({ ...s, label: `${utc(s.from).getUTCFullYear()}-${String(utc(s.from).getUTCMonth() + 1).padStart(2, "0")}` })), bottom: segments(a, "week") };
    case "월": return { top: segments(a, "year"), bottom: segments(a, "month") };
    case "분기": return { top: segments(a, "year"), bottom: segments(a, "quarter").map((s) => ({ ...s, label: s.label.split(" ")[1]! })) };
    default: return { top: [], bottom: segments(a, "year") };
  }
}
