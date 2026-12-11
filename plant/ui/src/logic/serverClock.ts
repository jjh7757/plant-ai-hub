// 서버 기준의 "오늘"·"지금". 시연은 서버의 날짜를 기준일로 옮겨 띄우므로(`*_DEMO_TODAY`), 화면도 브라우저 날짜가 아니라
// 서버가 알려 준 날짜(`/auth/me`의 `user.today`)를 따라야 한다. 날짜만 옮겨지고 시·분·초는 실제대로 흐른다(서버 `clock.set_today`).
// 서버가 날짜를 주지 않으면 브라우저 날짜를 그대로 쓴다.
import { todayString } from "./format";

const DATE = /^\d{4}-\d{2}-\d{2}$/;
const isDate = (v: unknown): v is string => typeof v === "string" && DATE.test(v);

/** 두 `YYYY-MM-DD` 사이의 일수(a − b). */
function dayDiff(a: string, b: string): number {
  const t = (s: string) => Date.UTC(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10));
  return Math.round((t(a) - t(b)) / 86_400_000);
}

// 로그인 때 한 번 정한 "서버 오늘 − 브라우저 오늘"(일). 정해 두면 자정을 넘겨도 같은 폭으로 옮긴다.
let shiftDays: number | null = null;

/** 로그인 정보(또는 POP 단말 정보)의 서버 오늘을 알린다. 날짜가 아니면 되돌려 브라우저 날짜를 쓴다. */
export function syncServerToday(today: unknown, now = new Date()): void {
  shiftDays = isDate(today) ? dayDiff(today, todayString(now)) : null;
}

/** 날짜가 옮겨진 폭(일). 서버가 알려 준 날짜가 없으면 0. */
export function serverShiftDays(user?: { today?: unknown } | null, now = new Date()): number {
  if (isDate(user?.today)) return dayDiff(user.today, todayString(now));
  return shiftDays ?? 0;
}

/** 서버의 지금: 브라우저 시각을 옮겨진 일수만큼 옮긴 시각(시·분·초는 브라우저 그대로). */
export function serverNow(user?: { today?: unknown } | null, now = new Date()): Date {
  const d = new Date(now.getTime());
  const n = serverShiftDays(user, now);
  if (n !== 0) d.setDate(d.getDate() + n);
  return d;
}

/** 서버의 오늘 `YYYY-MM-DD`. 서버가 준 날짜가 있으면 그것이다. */
export function serverToday(user?: { today?: unknown } | null, now = new Date()): string {
  return isDate(user?.today) ? user.today : todayString(serverNow(user, now));
}

/** 서버의 지금을 시간대 없는 지역 시각 글자(`YYYY-MM-DDTHH:MM[:SS]`)로. 서버가 저장한 일시와 같은 꼴이다. */
export function serverNowLocal(user?: { today?: unknown } | null, withSeconds = false, now = new Date()): string {
  const d = serverNow(user, now);
  const p = (n: number) => String(n).padStart(2, "0");
  const hm = `${todayString(d)}T${p(d.getHours())}:${p(d.getMinutes())}`;
  return withSeconds ? `${hm}:${p(d.getSeconds())}` : hm;
}
