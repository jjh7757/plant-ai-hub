// 로그인 뒤 돌아갈 주소(`next`)는 그룹웨어 안의 상대 경로만 받는다(01 4.4절 `auth_safe_next`).
// 서버가 다시 검사하는 것이 정본이고 이것은 화면 쪽 이중 장치다. 허용 머리의 기본값은 01 3.4절 `acct.login_next_prefixes` seed와 같다.
export const DEFAULT_NEXT_PREFIXES = ["/dashboard", "/org", "/approval/", "/approval/compose/erp/", "/settings/", "/me"];
const DEFAULT_PATH = "/dashboard";

export function safeNext(raw: string | null | undefined): string | null {
  if (!raw || !raw.startsWith("/")) return null;
  if (raw.startsWith("//") || raw.startsWith("/\\") || raw.includes("\\") || raw.includes("#")) return null;
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u001f\u007f]/.test(raw)) return null;
  if (/^[a-z][a-z0-9+.-]*:/i.test(raw)) return null;
  const path = raw.split("?")[0];
  return DEFAULT_NEXT_PREFIXES.some((p) => path === p || path.startsWith(p.endsWith("/") ? p : p + "/") || path === p.replace(/\/$/, "")) ? raw : null;
}

export const nextOrDefault = (raw: string | null | undefined) => safeNext(raw) ?? DEFAULT_PATH;

/** 로그인이 필요한 화면을 열었을 때 로그인 화면으로 보내는 주소. 경로만 싣는다. */
export function loginUrl(path: string): string {
  const n = safeNext(path);
  return n ? `/login?next=${encodeURIComponent(n)}` : "/login";
}
