// 화면 주소와 메뉴. 메뉴는 서버(`GET /api/v1/sy/me`)가 그룹으로 정해 주고, 화면은 그 목록만 그린다(01 2.2절).
import type { MenuItem } from "../api";

/** 그 주소를 메뉴의 어느 항목이 맡는가(가장 긴 머리). */
export function activeKey(menu: MenuItem[], pathname: string): string | null {
  let best: MenuItem | null = null;
  for (const m of menu) {
    if (pathname === m.path || pathname.startsWith(m.path + "/")) {
      if (!best || m.path.length > best.path.length) best = m;
    }
  }
  return best?.key ?? null;
}

/** 메뉴에 없는 주소(권한 밖)를 열면 첫 화면으로 보낸다. 알림함은 누구나. */
export function allowed(menu: MenuItem[], pathname: string): boolean {
  return pathname === "/" || activeKey(menu, pathname) !== null;
}

// 로그인 뒤 돌아갈 주소(`next`)는 허브 안의 경로만 받는다.
export function safeNext(raw: string | null | undefined): string | null {
  if (!raw || !raw.startsWith("/")) return null;
  if (raw.startsWith("//") || raw.includes("\\") || raw.includes("#")) return null;
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u001f\u007f]/.test(raw)) return null;
  if (raw === "/login" || raw.startsWith("/login?") || raw.startsWith("/setup")) return null;
  return raw;
}

export function loginUrl(path: string): string {
  const n = safeNext(path);
  return n && n !== "/" ? `/login?next=${encodeURIComponent(n)}` : "/login";
}
