// 간트 막대의 위치 계산(그리기와 분리). 행은 표의 보이는 행과 같은 순서다.
import { barTone, pct, type BarTone } from "./assign";
import { mainAssigneeName } from "./assignees";
import { barRect, parseDay, xOfDay, type Axis } from "./timeline";
import { hasChildren, type Dep, type WRow } from "./wbs";

export type BarKind = "bar" | "summary" | "milestone" | "none";
export interface GBar {
  key: string; kind: BarKind; x: number; w: number; doneW: number; done: number; tone: BarTone; critical: boolean;
  /** 예상 막대(계획완료 뒤로 예상완료까지) */
  fcX?: number; fcW?: number;
  label: string;
}

const str = (v: unknown): string | null => (typeof v === "string" && v ? v.slice(0, 10) : null);

/** 보이는 행(index 목록)마다 막대 하나. 날짜가 없으면 kind `none`. */
export function ganttBars(rows: WRow[], idxs: number[], axis: Axis, showCritical: boolean): GBar[] {
  return idxs.map((i) => {
    const r = rows[i]!, v = r.v;
    const from = str(v.plan_from), to = str(v.plan_to);
    const base = { key: r.key, doneW: 0, done: pct(v.done_rate), tone: barTone(v.status as string | null), critical: showCritical && !!v.is_critical, label: mainAssigneeName(v.assignees) };
    if (!from || !to || i === 0) return { ...base, kind: "none" as const, x: 0, w: 0 };
    if (v.is_milestone) return { ...base, kind: "milestone" as const, x: xOfDay(axis, parseDay(to)) + axis.px / 2, w: 0 };
    const rc = barRect(axis, from, to);
    if (!rc) return { ...base, kind: "none" as const, x: 0, w: 0 };
    const kind: BarKind = hasChildren(rows, i) ? "summary" : "bar";
    const out: GBar = { ...base, kind, x: rc.x, w: rc.w, doneW: rc.w * (base.done / 100) };
    const fc = str(v.fc_to);
    if (kind === "bar" && fc && fc > to) {
      const f = barRect(axis, to, fc);
      if (f) { out.fcX = f.x + Math.min(axis.px, f.w); out.fcW = Math.max(3, f.w - axis.px); }
    }
    return out;
  });
}

export interface DepLine { from: string; to: string; critical: boolean; x1: number; y1: number; x2: number; y2: number }

/** 선행 연결선: 선행 막대 끝(오른쪽) → 후속 막대 시작(왼쪽). 둘 다 보이고 막대가 있을 때만. y는 보이는 줄 번호 × 줄 높이의 가운데. */
export function depLines(deps: Dep[], idxs: number[], rows: WRow[], bars: GBar[], rowH: number, showCritical: boolean): DepLine[] {
  const pos = new Map(idxs.map((ri, n) => [rows[ri]!.key, n]));
  const out: DepLine[] = [];
  for (const d of deps) {
    const a = pos.get(d.pred), b = pos.get(d.succ);
    if (a === undefined || b === undefined) continue;
    const pa = bars[a]!, sb = bars[b]!;
    if (pa.kind === "none" || sb.kind === "none") continue;
    const x1 = pa.kind === "milestone" ? pa.x + 5 : pa.x + pa.w;
    const x2 = sb.kind === "milestone" ? sb.x - 5 : sb.x;
    const crit = showCritical && !!rows[idxs[a]!]!.v.is_critical && !!rows[idxs[b]!]!.v.is_critical;
    out.push({ from: d.pred, to: d.succ, critical: crit, x1, y1: a * rowH + rowH / 2, x2, y2: b * rowH + rowH / 2 });
  }
  return out;
}

/** 연결선의 꺾임 경로. 후속이 선행 끝보다 왼쪽이면 한 줄 아래로 돌아 들어간다. */
export function depPath(l: DepLine, rowH: number): string {
  const g = 6;
  if (l.x2 >= l.x1 + g * 2) return `M${l.x1},${l.y1} H${l.x1 + g} V${l.y2} H${l.x2}`;
  const mid = l.y1 + (l.y2 >= l.y1 ? rowH / 2 : -rowH / 2);
  return `M${l.x1},${l.y1} H${l.x1 + g} V${mid} H${l.x2 - g} V${l.y2} H${l.x2}`;
}
