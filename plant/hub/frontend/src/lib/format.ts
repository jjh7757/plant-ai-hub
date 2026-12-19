// 표시 형식. 서버 시각은 한국 표준시의 ISO 글(시간대 없음)이다.

/** `2026-12-19T07:30:12` → `2026-12-19 07:30` (초는 `withSec`일 때만) */
export function dt(v: string | null | undefined, withSec = false): string {
  if (!v) return "";
  const m = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(:\d{2})?/.exec(v);
  if (!m) return v;
  return `${m[1]} ${m[2]}${withSec && m[3] ? m[3] : ""}`;
}

export function bytes(n: number | null | undefined): string {
  if (n == null) return "";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${i === 0 ? v : v.toFixed(1)} ${units[i]}`;
}

export function seconds(n: number | null | undefined): string {
  if (n == null) return "";
  if (n < 60) return `${n}초`;
  const m = Math.floor(n / 60);
  const s = n % 60;
  return s ? `${m}분 ${s}초` : `${m}분`;
}

/** 값 하나를 짧은 글로(근거 항목·세부 표). 객체는 JSON 한 줄. */
export function brief(v: unknown): string {
  if (v === null || v === undefined) return "";
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  try { return JSON.stringify(v); } catch { return String(v); }
}

export const pretty = (v: unknown) => {
  try { return JSON.stringify(v, null, 2); } catch { return String(v); }
};
