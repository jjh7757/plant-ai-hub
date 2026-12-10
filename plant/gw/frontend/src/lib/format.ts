// 화면들이 같이 쓰는 작은 도우미: 쿼리 문자열, 날짜 글자, 오류 문구, 링크 검사.
import { ApiError } from "@plant/ui";

/** 값이 비어 있는 것은 빼고 쿼리 문자열을 만든다. 토큰·비밀은 여기에 싣지 않는다. */
export function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "" || v === false) continue;
    sp.set(k, String(v));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

/** 서버가 주는 시각은 `YYYY-MM-DDTHH:MM:SS`(시간대 없음)다. 글자로만 자른다. */
export const fmtDate = (s?: string | null) => (s ? s.slice(0, 10) : "");
export const fmtDateTime = (s?: string | null) => (s ? s.slice(0, 16).replace("T", " ") : "");
export const fmtMonthDay = (s?: string | null) => (s ? s.slice(5, 10) : "");

export function todayStr(): string {
  const d = new Date();
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

/** 오류에서 화면에 보일 문구를 뽑는다. 서버의 `message`를 그대로 쓴다. */
export function errMsg(e: unknown, fallback = "처리하지 못했습니다."): string {
  if (e instanceof ApiError) return e.message || fallback;
  return e instanceof Error && e.message ? e.message : fallback;
}

/** 링크 주소를 검사한다. 그룹웨어 안의 경로(`/…`)이거나 http(s) 주소만 쓴다. `javascript:` 같은 것은 버린다. */
export function checkHref(url?: string | null): { href: string; internal: boolean } | null {
  if (!url) return null;
  if (url.startsWith("/") && !url.startsWith("//") && !url.includes("\\")) return { href: url, internal: true };
  try {
    const u = new URL(url);
    if (u.protocol === "http:" || u.protocol === "https:") return { href: u.href, internal: false };
  } catch { /* 주소가 아님 */ }
  return null;
}

/** 클립보드에 글자를 넣는다. 안 되면 숨은 입력 칸으로 복사한다. 성공 여부를 돌려준다. */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch { /* 막힘 */ }
    ta.remove();
    return ok;
  }
}
