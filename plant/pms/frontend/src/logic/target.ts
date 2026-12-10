// 화면 열기 목표(Drill-Through·알림 링크·행 누르기)의 순수 로직.
import type { Json, MenuNode, OpenRequest } from "@plant/ui";

/** 열 화면. `key`가 있으면 그 문서(상세 창)를 조회해 열고, 없으면 `cond`를 채워 목록을 조회한다. */
export interface ScreenTarget { programId: string; cond?: Json; key?: Json }

/** 화면 ID의 앞 두 자리 → 백엔드 모듈 약칭(화면 API 주소 `/api/v1/pms/{모듈}/{화면ID}`). */
const MODULE_OF: Record<string, string> = { "01": "sy", "02": "pj", "03": "wk", "04": "gr", "05": "mf", "06": "rp" };

/** 메뉴에 잎으로 없는 화면(상세 창)의 API 주소. 모르는 화면이면 undefined. */
export function screenPrefix(programId: string): string | undefined {
  const mod = MODULE_OF[programId.slice(0, 2)];
  return mod && /^\d{2}-\d{2}$/.test(programId) ? `/api/v1/pms/${mod}/${programId}` : undefined;
}

/** 공용 틀의 `openScreen` 요청으로 바꾼다. 키로 여는 상세 창은 메뉴에 없으므로 주소를 직접 알려 준다. */
export function toOpenRequest(t: ScreenTarget): OpenRequest {
  if (t.key) return { programId: t.programId, key: t.key, apiPrefix: screenPrefix(t.programId) };
  return { programId: t.programId, cond: t.cond ?? {} };
}

function leavesOf(nodes: MenuNode[], programId: string, out: MenuNode[] = []): MenuNode[] {
  for (const n of nodes) {
    if (n.program_id === programId) out.push(n);
    if (n.children) leavesOf(n.children, programId, out);
  }
  return out;
}

/** 목록 화면이 메뉴에 있고 지금 열 수 있는가. */
export const menuHas = (menu: MenuNode[], programId: string): boolean =>
  leavesOf(menu, programId).some((n) => n.implemented !== false && n.can_read !== false);

/** 누를 수 있는 목표인가: 키로 여는 상세 창은 늘(권한은 서버가 판정), 목록은 메뉴에서 열 수 있을 때만. */
export const canOpen = (menu: MenuNode[], t: ScreenTarget | null | undefined): t is ScreenTarget =>
  !!t && (!!t.key || menuHas(menu, t.programId));

/** Jump 응답(`key`·`init`·`cond`)을 열기 요청으로. 키로 여는 상세 창은 메뉴에 없으므로 주소를 함께 넘긴다. */
export function jumpRequest(j: { program_id: string; key?: Json; init?: OpenRequest["init"]; cond?: Json }): OpenRequest {
  if (j.key) return toOpenRequest({ programId: j.program_id, key: j.key });
  if (j.init) return { programId: j.program_id, init: j.init };
  return { programId: j.program_id, cond: j.cond ?? {} };
}
