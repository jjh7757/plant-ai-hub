// 대시보드 차트의 좌표 계산. 그리는 일은 `screens/parts/`가 하고, 여기는 숫자만 다룬다.
import { fmtDay, isDate, parseDay } from "./timeline";

export const STATUS_COLOR: Record<string, string> = {
  wait: "#9aa0a6", running: "#1f8a8a", delay: "#c0392b", done: "#2c6fbb", hold: "#d4a017",
  pass: "#2e8b57", partial: "#d4a017", fail: "#c0392b", none: "#9aa0a6",
};
/** 키가 정해지지 않은 조각(이슈 구분·유형 등)에 돌려 쓰는 색 */
export const SERIES_COLORS = ["#2c6fbb", "#1f8a8a", "#d4a017", "#c0392b", "#7a5fb0", "#8d939a", "#c77700", "#4a8f3c"];
export const colorOf = (key: string, i: number): string => STATUS_COLOR[key] ?? SERIES_COLORS[i % SERIES_COLORS.length]!;

// ---------------------------------------------------------------- 도넛

export interface DonutItem { key: string; label: string; cnt: number }
export interface DonutSlice extends DonutItem { frac: number; a0: number; a1: number }

const TAU = Math.PI * 2;

/** 12시 방향에서 시계 방향으로 조각의 각도(라디안)를 정한다. 합이 0이면 빈 목록. 음수·NaN 건수는 0으로 본다. */
export function donutSlices(items: DonutItem[]): DonutSlice[] {
  const n = (v: number) => (Number.isFinite(v) && v > 0 ? v : 0);
  const total = items.reduce((a, i) => a + n(i.cnt), 0);
  if (total <= 0) return [];
  let at = 0;
  const out: DonutSlice[] = [];
  for (const i of items) {
    const frac = n(i.cnt) / total;
    if (frac <= 0) continue;
    out.push({ ...i, frac, a0: at * TAU, a1: (at + frac) * TAU });
    at += frac;
  }
  return out;
}

const pt = (cx: number, cy: number, r: number, a: number) => `${round(cx + r * Math.sin(a))} ${round(cy - r * Math.cos(a))}`;
const round = (v: number) => Math.round(v * 100) / 100;

/** 도넛 한 조각의 SVG 경로(바깥 반지름 r1, 안쪽 r0). 한 바퀴를 다 채우면 반원 둘로 그린다. */
export function arcPath(cx: number, cy: number, r0: number, r1: number, a0: number, a1: number): string {
  if (a1 - a0 >= TAU - 1e-6) {
    return `M ${pt(cx, cy, r1, 0)} A ${r1} ${r1} 0 1 1 ${pt(cx, cy, r1, Math.PI)} A ${r1} ${r1} 0 1 1 ${pt(cx, cy, r1, 0)} `
      + `M ${pt(cx, cy, r0, 0)} A ${r0} ${r0} 0 1 0 ${pt(cx, cy, r0, Math.PI)} A ${r0} ${r0} 0 1 0 ${pt(cx, cy, r0, 0)} Z`;
  }
  const large = a1 - a0 > Math.PI ? 1 : 0;
  return `M ${pt(cx, cy, r1, a0)} A ${r1} ${r1} 0 ${large} 1 ${pt(cx, cy, r1, a1)} L ${pt(cx, cy, r0, a1)} A ${r0} ${r0} 0 ${large} 0 ${pt(cx, cy, r0, a0)} Z`;
}

export const percentText = (frac: number): string => `${Math.round(frac * 1000) / 10}%`;

// ---------------------------------------------------------------- 막대 눈금

/** 0에서 시작하는 보기 좋은 눈금(1·2·5 × 10ⁿ). `max`가 0 이하이면 0~4. */
export function niceScale(max: number, count = 4): { max: number; step: number; ticks: number[] } {
  if (!(max > 0) || !Number.isFinite(max)) return { max: 4, step: 1, ticks: [0, 1, 2, 3, 4] };
  const raw = max / count;
  const pow = 10 ** Math.floor(Math.log10(raw));
  const f = raw / pow;
  const step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * pow;
  const top = Math.ceil(max / step) * step;
  const ticks: number[] = [];
  for (let v = 0; v <= top + step / 2; v += step) ticks.push(Math.round(v * 1e6) / 1e6);
  return { max: top, step, ticks };
}

export interface StackSeg { series: number; from: number; to: number }
/** 누적 막대 한 줄: 값 목록 → 칸마다 [from, to](누계). 음수·null은 0. */
export function stackSegments(values: (number | null | undefined)[]): StackSeg[] {
  let at = 0;
  return values.map((v, series) => {
    const n = typeof v === "number" && v > 0 ? v : 0;
    const seg = { series, from: at, to: at + n };
    at += n;
    return seg;
  });
}
export const stackTotal = (values: (number | null | undefined)[]): number => values.reduce<number>((a, v) => a + (typeof v === "number" && v > 0 ? v : 0), 0);

/** 점 목록 → SVG 경로. 값이 없는 점(null)에서 선을 끊는다. */
export function linePath(points: { x: number; y: number | null }[]): string {
  let d = "";
  let pen = false;
  for (const p of points) {
    if (p.y == null || !Number.isFinite(p.y)) { pen = false; continue; }
    d += `${pen ? "L" : "M"} ${round(p.x)} ${round(p.y)} `;
    pen = true;
  }
  return d.trim();
}

// ---------------------------------------------------------------- S-Curve

export interface CurvePoint { date: string; plan: number | null; actual: number | null; forecast: number | null }
export interface CurveBox { w: number; h: number; l: number; r: number; t: number; b: number }
export interface CurveGeom {
  plot: { l: number; t: number; r: number; b: number };
  xOf: (date: string) => number;
  yOf: (v: number) => number;
  paths: { plan: string; actual: string; forecast: string };
  todayX: number | null;
  yTicks: { v: number; y: number }[];
  xTicks: { x: number; label: string }[];
  /** 점 하나하나의 좌표(눌러 볼 수 있는 점·말풍선용) */
  dots: { date: string; x: number; plan: number | null; actual: number | null; forecast: number | null }[];
}

/** 점(날짜 순) → 좌표. 세로축은 0~100%(100을 넘는 값이 있으면 그만큼 늘린다). 가로축은 첫 점~끝 점과 오늘. 점이 없으면 null. */
export function scurveGeom(points: CurvePoint[], box: CurveBox, today?: string | null): CurveGeom | null {
  const valid = points.filter((p) => isDate(p.date)).sort((a, b) => (a.date < b.date ? -1 : 1));
  if (!valid.length) return null;
  const days = valid.map((p) => parseDay(p.date));
  const td = isDate(today) ? parseDay(today) : null;
  const lo = Math.min(...days, ...(td != null ? [td] : []));
  const hi = Math.max(...days, ...(td != null ? [td] : []));
  const plot = { l: box.l, t: box.t, r: box.w - box.r, b: box.h - box.b };
  const span = Math.max(hi - lo, 1);
  const xOf = (date: string) => plot.l + ((parseDay(date) - lo) / span) * (plot.r - plot.l);
  const topVal = Math.max(100, ...valid.flatMap((p) => [p.plan, p.actual, p.forecast]).filter((v): v is number => typeof v === "number"));
  const yOf = (v: number) => plot.b - (Math.min(Math.max(v, 0), topVal) / topVal) * (plot.b - plot.t);
  const series = (k: "plan" | "actual" | "forecast") => linePath(valid.map((p) => ({ x: xOf(p.date), y: p[k] == null ? null : yOf(p[k]!) })));
  const yTicks = [0, 25, 50, 75, 100].filter((v) => v <= topVal).map((v) => ({ v, y: yOf(v) }));
  // 가로 눈금: 달 첫날. 너무 많으면 건너뛴다(대략 8개 안팎).
  const months: { day: number; label: string }[] = [];
  const first = new Date(lo * 86_400_000);
  for (let y = first.getUTCFullYear(), m = first.getUTCMonth(); ; ) {
    const day = Math.round(Date.UTC(y, m, 1) / 86_400_000);
    if (day > hi) break;
    if (day >= lo) months.push({ day, label: `${String(y).slice(2)}-${String(m + 1).padStart(2, "0")}` });
    if (m === 11) { y++; m = 0; } else m++;
  }
  const skip = Math.max(1, Math.ceil(months.length / 8));
  const xTicks = months.filter((_, i) => i % skip === 0).map((m) => ({ x: xOf(fmtDay(m.day)), label: m.label }));
  return {
    plot, xOf, yOf, paths: { plan: series("plan"), actual: series("actual"), forecast: series("forecast") },
    todayX: td != null ? xOf(fmtDay(td)) : null, yTicks, xTicks,
    dots: valid.map((p) => ({ date: p.date, x: xOf(p.date), plan: p.plan, actual: p.actual, forecast: p.forecast })),
  };
}

// ---------------------------------------------------------------- 리스크 매트릭스

export type RiskGrade = "낮음" | "중간" | "높음";
/** 위험도(발생 × 영향) → 칸 색 단계. 백엔드 `grade_of`와 같다: 1~2 낮음, 3~4 중간, 6~9 높음. */
export const riskGrade = (score: number): RiskGrade => (score <= 2 ? "낮음" : score <= 4 ? "중간" : "높음");
export const RISK_COLOR: Record<RiskGrade, string> = { 낮음: "#e3f0e6", 중간: "#fbe9b7", 높음: "#f3b6ae" };

export interface MatrixCell { prob: number; impact: number; count: number; score: number; grade: RiskGrade }
/** 9칸을 줄(발생가능성 3→1, 위에서 아래)·열(영향정도 1→3) 순서의 3×3 격자로. 빠진 칸은 0건. */
export function matrixGrid(rows: { prob?: unknown; impact?: unknown; count?: unknown }[]): MatrixCell[][] {
  const cnt = new Map<string, number>();
  for (const r of rows) {
    const p = Number(r.prob), i = Number(r.impact);
    if (p >= 1 && p <= 3 && i >= 1 && i <= 3) cnt.set(`${p}.${i}`, (cnt.get(`${p}.${i}`) ?? 0) + (Number(r.count) || 0));
  }
  return [3, 2, 1].map((prob) => [1, 2, 3].map((impact) => {
    const score = prob * impact;
    return { prob, impact, count: cnt.get(`${prob}.${impact}`) ?? 0, score, grade: riskGrade(score) };
  }));
}

// ---------------------------------------------------------------- 기간 막대(퍼센트 위치)

/** 날짜 칸 `[from, to]`을 축(`start`~`end`)의 0~100(%) 위치로. `to`가 든 날까지 칠하고, 축 밖은 잘라 내며, 전부 밖이면 null. */
export function spanPercent(from: string, to: string, start: string, end: string): { left: number; width: number } | null {
  const s = parseDay(start), e = parseDay(end);
  const total = e - s + 1;
  if (!(total > 0)) return null;
  let f = parseDay(from), t = parseDay(to);
  if (t < f) [f, t] = [t, f];
  if (t < s || f > e) return null;
  f = Math.max(f, s); t = Math.min(t, e);
  return { left: ((f - s) / total) * 100, width: Math.max(0.6, ((t - f + 1) / total) * 100) };
}
