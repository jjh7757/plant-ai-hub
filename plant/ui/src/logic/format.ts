// 숫자·날짜 값의 형식. 소수는 부동소수 오차를 피하려고 문자열로만 다룬다(규격 1.2절).
import type { Field, FieldType } from "../api/types";

/** 유형별 소수 자릿수 상한. 규격 1.2절: qty 5, price 4, rate 2, int·amount 0. */
export function maxDecimalsOf(type: FieldType): number {
  switch (type) {
    case "qty": return 5;
    case "price": return 4;
    case "rate": return 2;
    default: return 0;
  }
}

export const isNumericType = (type: FieldType) =>
  type === "int" || type === "qty" || type === "price" || type === "amount" || type === "rate";

/** 입력 중인 글자를 걸러 낸다. 쉼표·공백은 지우고, 허용하지 않는 글자가 있으면 null(변경 무시). */
export function sanitizeTyping(text: string, maxDecimals: number): string | null {
  const t = text.replace(/[,\s]/g, "");
  if (t === "") return "";
  const re = maxDecimals > 0 ? /^-?\d*\.?\d*$/ : /^-?\d*$/;
  if (!re.test(t)) return null;
  const dot = t.indexOf(".");
  if (dot >= 0 && t.length - dot - 1 > maxDecimals) return t.slice(0, dot + 1 + maxDecimals);
  return t;
}

/** 입력 글자를 저장용 문자열로 바꾼다. 숫자가 아니면 null. "007.50" → "7.5", "-0" → "0". */
export function canonicalDecimal(text: string): string | null {
  const t = text.replace(/[,\s]/g, "");
  if (!/^-?(\d+\.?\d*|\.\d+)$/.test(t)) return null;
  const neg = t.startsWith("-");
  const body = neg ? t.slice(1) : t;
  let [int = "", frac = ""] = body.split(".");
  int = int.replace(/^0+(?=\d)/, "");
  if (int === "") int = "0";
  frac = frac.replace(/0+$/, "");
  const out = frac ? `${int}.${frac}` : int;
  return neg && out !== "0" ? `-${out}` : out;
}

function group(int: string): string {
  return int.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

/** 천 단위 쉼표와 자릿수. minDecimals만큼은 0으로 채운다(rate는 2). */
export function formatDecimal(value: unknown, maxDecimals: number, minDecimals = 0): string {
  if (value === null || value === undefined || value === "") return "";
  const c = canonicalDecimal(String(value));
  if (c === null) return String(value);
  const neg = c.startsWith("-");
  const body = neg ? c.slice(1) : c;
  const [int = "0", fracRaw = ""] = body.split(".");
  let frac = fracRaw.slice(0, maxDecimals);
  while (frac.length < minDecimals) frac += "0";
  return `${neg ? "-" : ""}${group(int)}${frac ? "." + frac : ""}`;
}

/** 합계처럼 서버가 준 값이 문자열·숫자 어느 쪽이어도 받는다. */
export function formatByType(field: Pick<Field, "type">, value: unknown): string {
  if (value === null || value === undefined) return "";
  switch (field.type) {
    case "int": case "amount": return formatDecimal(value, 0);
    case "qty": return formatDecimal(value, 5);
    case "price": return formatDecimal(value, 4);
    case "rate": return formatDecimal(value, 2, 2);
    case "check": return value === true || value === "true" ? "Y" : "";
    case "datetime": return String(value).replace("T", " ");
    case "yyyymm": {
      const s = String(value);
      return /^\d{6}$/.test(s) ? `${s.slice(0, 4)}-${s.slice(4)}` : s;
    }
    default: return String(value);
  }
}

/** 편집 칸이 값으로 내보낼 모양. int·amount는 JSON 정수, 나머지 소수는 문자열(규격 1.2절). */
export function parseNumeric(type: FieldType, text: string): string | number | null {
  const c = canonicalDecimal(text);
  if (c === null) return null;
  return type === "int" || type === "amount" ? Number(c) : c;
}

/** `YYYYMM` ↔ `<input type=month>`의 `YYYY-MM`. */
export const yyyymmToMonth = (v: unknown) => {
  const s = typeof v === "string" ? v : "";
  return /^\d{6}$/.test(s) ? `${s.slice(0, 4)}-${s.slice(4)}` : "";
};
export const monthToYyyymm = (v: string) => v.replace("-", "");

export function todayString(now = new Date()): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`;
}
