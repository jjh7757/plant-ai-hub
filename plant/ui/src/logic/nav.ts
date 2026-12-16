// 주소와 Jump 응답을 화면 열기 요청으로 바꾸는 순수 로직.
import type { Json, JumpResponse } from "../api/types";

/** `/s/FrmWDACust` → `FrmWDACust`. 화면 주소가 아니면 undefined. */
export const programIdFromPath = (pathname: string): string | undefined => /^\/s\/([^/]+)/.exec(pathname)?.[1];

/** Jump 응답 ②(key)면 있는 문서를 조회해 열고, ①(init)이면 새 문서로 연다(규격 2절). */
export function jumpToOpenRequest(res: JumpResponse) {
  if (res.key) return { programId: res.program_id, key: res.key };
  if (res.init) return { programId: res.program_id, init: res.init };
  // ③ 조회조건을 채워 바로 조회한다. cond가 비어 있으면 조건 없이 조회.
  return { programId: res.program_id, cond: res.cond ?? {} };
}

import type { MenuNode } from "../api/types";

/** 같은 조건인지 비교하는 서명(값은 문자열로 본다, 키 순서 무관) */
export const condSig = (c?: Json | null) =>
  JSON.stringify(Object.entries(c ?? {}).map(([k, v]) => [k, String(v)]).sort(([a], [b]) => (a < b ? -1 : 1)));

/** 주소의 `?a=1&b=2` → 고정 조건. 없으면 undefined. */
export function condFromSearch(search: string): Json | undefined {
  const sp = new URLSearchParams(search);
  const out: Json = {};
  sp.forEach((v, k) => { out[k] = v; });
  return Object.keys(out).length ? out : undefined;
}
export const searchOfCond = (c?: Json | null) => {
  const e = Object.entries(c ?? {});
  return e.length ? "?" + new URLSearchParams(e.map(([k, v]) => [k, String(v)])).toString() : "";
};

/** 모든 조회 요청의 cond에 고정 조건을 덮어 넣는다. */
export const withFixed = (cond: Json, fixed?: Json | null): Json => ({ ...cond, ...(fixed ?? {}) });

function leaves(nodes: MenuNode[], programId: string, out: MenuNode[] = []): MenuNode[] {
  for (const n of nodes) {
    if (n.program_id === programId) out.push(n);
    if (n.children) leaves(n.children, programId, out);
  }
  return out;
}

/** 같은 프로그램ID의 화면 노드가 여럿(고정 조건이 다름)이면 cond가 맞는 것, 조건을 안 주면 고정 조건이 없는 것을 먼저 고른다. */
export function findLeaf(nodes: MenuNode[], programId: string, cond?: Json): MenuNode | undefined {
  const all = leaves(nodes, programId);
  if (cond) return all.find((n) => condSig(n.cond) === condSig(cond));
  return all.find((n) => !n.cond || !Object.keys(n.cond).length) ?? all[0];
}

/**
 * 화면 주소(`#/s/프로그램ID?…`)를 열기 요청으로 바꾼다. 메뉴에 없으면 undefined.
 * 주소의 조건이 메뉴의 고정 조건과 같으면 그 항목이고, 아니면 조회조건을 채워 바로 조회한다(알림·안내 페이지의 링크).
 */
export function requestFromUrl(nodes: MenuNode[], programId: string, search: string): { programId: string; fixedCond?: Json; cond?: Json } | undefined {
  const c = condFromSearch(search);
  if (findLeaf(nodes, programId, c)) return { programId, fixedCond: c };
  const leaf = c && findLeaf(nodes, programId);
  return leaf && !Object.keys(leaf.cond ?? {}).length ? { programId, cond: c } : undefined;
}

/** 화면 노드를 지금 열 수 있는가. 아니면 이유 문구. */
export function unavailableReason(leaf: MenuNode | undefined): string | null {
  if (!leaf) return "없는 화면입니다.";
  if (leaf.implemented === false) return "준비 중인 화면입니다.";
  if (leaf.can_read === false) return "이 화면의 읽기 권한이 없습니다.";
  return null;
}
