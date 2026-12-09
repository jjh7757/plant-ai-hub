// 담당자(자원 배정) 칸: 글자와 배정 창의 계산.
import type { Json } from "@plant/ui";

export interface Assignee { user_seq: number; user_name?: string | null; unit_pct?: number; is_main?: boolean }
export interface TeamMember { user_seq: number; user_name: string; dept_name?: string | null; roles?: string[]; can_assign?: boolean; can_approve?: boolean }

/** `이름(단위%)`을 쉼표로 이은 글. 대표가 앞에 온다. */
export function assigneeText(list: unknown): string {
  const a = (Array.isArray(list) ? (list as Assignee[]) : []);
  return [...a].sort((x, y) => Number(!!y.is_main) - Number(!!x.is_main))
    .map((x) => `${x.user_name ?? x.user_seq}${x.unit_pct !== undefined && x.unit_pct !== 100 ? `(${x.unit_pct}%)` : ""}`).join(", ");
}

/** 배정 창에서 고른 사람들을 저장할 목록으로. 대표가 없으면 첫 사람이 대표. 단위는 1~100. */
export function toAssignees(picked: { user_seq: number; user_name: string; unit_pct: number; is_main: boolean }[]): Assignee[] {
  const hasMain = picked.some((p) => p.is_main);
  return picked.map((p, i) => ({ user_seq: p.user_seq, user_name: p.user_name, unit_pct: Math.max(1, Math.min(100, Math.round(p.unit_pct) || 100)), is_main: hasMain ? p.is_main : i === 0 }));
}

export const mainAssigneeName = (list: unknown): string => {
  const a = (Array.isArray(list) ? (list as Assignee[]) : []);
  const m = a.find((x) => x.is_main) ?? a[0];
  return m ? String(m.user_name ?? m.user_seq) : "";
};

export const asJsonList = (a: Assignee[]): Json[] => a.map((x) => ({ ...x }));
