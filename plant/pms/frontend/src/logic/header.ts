// 상단 띠(알림 종·통합 검색)의 순수 계산.
import type { ScreenTarget } from "./target";

/** 종 아이콘의 숫자: 0이면 점도 숫자도 없다, 99를 넘으면 `99+`. */
export function bellLabel(unread: number): string {
  if (!(unread > 0)) return "";
  return unread > 99 ? "99+" : String(Math.floor(unread));
}

export interface BellItem {
  item_seq: number;
  message: string;
  importance?: string;
  link_url?: string | null;
  pjt_no?: string | null;
  read: boolean;
  created_at?: string;
  merged_count?: number;
}

/** 줄을 읽음으로 바꾼 새 목록(같은 줄은 그대로 두고 새 배열만 만든다). `ids`가 null이면 모두. */
export function markRead(items: BellItem[], ids: number[] | null): BellItem[] {
  const set = ids ? new Set(ids) : null;
  return items.map((i) => (!i.read && (!set || set.has(i.item_seq)) ? { ...i, read: true } : i));
}

/** 안 읽은 수를 줄 수만큼 줄인다(서버 값을 다시 받기 전의 즉시 반영). 0 밑으로 내려가지 않는다. */
export const unreadAfterRead = (unread: number, items: BellItem[], ids: number[] | null): number => {
  const set = ids ? new Set(ids) : null;
  const n = items.filter((i) => !i.read && (!set || set.has(i.item_seq))).length;
  return ids === null ? 0 : Math.max(0, unread - n);
};

/** 통합 검색: 앞뒤 공백을 뗀 글이 두 글자 이상이어야 한다. 아니면 null. */
export function searchTerm(raw: string): string | null {
  const q = raw.trim();
  return [...q].length >= 2 ? q : null;
}

export type { ScreenTarget };

// 알림의 `link_url`은 웹 주소 모양(`/projects/3/tasks`)이다(백엔드 시드 `*/seed/*rules*.py`의 `link_tpl`을 채운 상대 주소). 그 주소를 화면 ID로 옮기는 표.
// 프로젝트 화면은 조건 `pjt_seq`를 채워 바로 조회한다. 뒤의 `?task=…`·`?gate=…` 같은 대상 지정은 읽지 않고 그 프로젝트의 목록 화면까지만 연다
// (상세 창을 열려면 키가 필요한데 주소에는 번호만 있어 열 수 있는지 알 수 없다). 표에 없는 주소는 null(열지 않는다).
const PROJECT_TABS: Record<string, string> = {
  summary: "02-03", info: "02-04", tasks: "02-06", "baseline-diff": "02-11", delay: "03-08", issues: "04-08", "gate-review": "04-01",
  risks: "04-10", deliverables: "04-14", units: "05-01", ncr: "05-04", procurement: "05-07", dashboard: "06-02", cost: "06-07",
};
const SETTINGS: Record<string, string> = {
  users: "01-04", orgs: "01-05", groups: "01-06", menus: "01-07", codes: "01-08", notifications: "01-09", integration: "01-11",
  system: "01-16", audit: "01-17", stages: "02-13", "wbs-templates": "02-14", "gate-criteria": "04-06", "deliverable-types": "04-17",
};
/** 프로젝트 번호가 없는 전역 주소 */
const GLOBAL: Record<string, ScreenTarget> = {
  "/my/tasks": { programId: "03-01" },
  "/projects/approvals": { programId: "03-04" },
};

export function linkToScreen(link: string | null | undefined): ScreenTarget | null {
  if (!link) return null;
  const [rawPath, rawQuery] = link.split("?");
  const path = (rawPath ?? "").replace(/\/+$/, "");
  if (GLOBAL[path]) return GLOBAL[path]!;
  // 내 이슈 목록(`/issues?action_user=me&issue=…`): 내가 조치자인 이슈
  if (path === "/issues") return new URLSearchParams(rawQuery ?? "").get("action_user") === "me" ? { programId: "04-07", cond: { mine_action: true } } : { programId: "04-07" };
  let m = /^\/projects\/(\d+)\/([a-z-]+)$/.exec(path);
  if (m) {
    const programId = PROJECT_TABS[m[2]!];
    return programId ? { programId, cond: { pjt_seq: Number(m[1]) } } : null;
  }
  m = /^\/settings\/([a-z-]+)$/.exec(path);
  if (m) {
    const programId = SETTINGS[m[1]!];
    return programId ? { programId } : null;
  }
  return null;
}
