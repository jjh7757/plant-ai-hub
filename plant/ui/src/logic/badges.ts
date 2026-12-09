// 건수 배지: 누르면 배지의 cond를 지금 조회조건에 덮어 다시 조회하고, 같은 배지를 다시 누르면 덮기 전 값으로 돌린다.
import type { BadgeDef, Json } from "../api/types";

/** 덮어쓰기 전 값. 칸이 없었으면 `had: false`(풀 때 칸을 지운다). */
export interface BadgeState {
  activeId: string | null;
  saved: Record<string, { had: boolean; value?: unknown }>;
}

export const NO_BADGE: BadgeState = { activeId: null, saved: {} };

/** 배지가 덮었던 칸을 원래대로 돌린다. */
export function releaseBadge(cond: Json, st: BadgeState): Json {
  const out: Json = { ...cond };
  for (const [k, s] of Object.entries(st.saved)) {
    if (s.had) out[k] = s.value; else delete out[k];
  }
  return out;
}

/** 배지를 눌렀을 때의 새 조회조건과 상태. 눌려 있는 배지를 다시 누르면 풀린다. 다른 배지가 눌려 있었으면 먼저 풀고 덮는다. */
export function pressBadge(cond: Json, badges: BadgeDef[], id: string, st: BadgeState): { cond: Json; state: BadgeState } {
  if (st.activeId === id) return { cond: releaseBadge(cond, st), state: NO_BADGE };
  const b = badges.find((x) => x.id === id);
  if (!b) return { cond, state: st };
  const base = st.activeId ? releaseBadge(cond, st) : cond;
  const saved: BadgeState["saved"] = {};
  const next: Json = { ...base };
  for (const [k, v] of Object.entries(b.cond)) {
    saved[k] = k in base ? { had: true, value: base[k] } : { had: false };
    next[k] = v;
  }
  return { cond: next, state: { activeId: id, saved } };
}

/** 사용자가 배지가 덮은 칸을 직접 고쳤으면 배지 강조를 푼다(칸은 사용자가 고친 값 그대로). */
export function badgeStaleAfterEdit(st: BadgeState, patch: Json): boolean {
  return st.activeId !== null && Object.keys(patch).some((k) => k in st.saved);
}

export const badgeCount = (counts: Record<string, number> | undefined, id: string): number | null =>
  counts && typeof counts[id] === "number" ? counts[id]! : null;
