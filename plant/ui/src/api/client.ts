// fetch 래퍼. 세션은 HttpOnly 쿠키라 credentials: "include", GET이 아닌 요청에는 X-CSRF-Token을 싣는다.
import { bytesFromBase64 } from "../logic/files";
import type { ServerFieldError } from "./types";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public errors: ServerFieldError[] = [],
    /** 오류 응답의 JSON 본문 전체(code·message 말고 화면이 읽을 추가 항목이 있을 때: 엑셀 사유 확인 등) */
    public body: Record<string, unknown> = {},
  ) {
    super(message);
  }
}

let csrfToken = "";
let unauthorizedHandler: (() => void) | null = null;
let apiBase = "/api/v1";

export const setCsrfToken = (t: string | undefined | null) => { csrfToken = t ?? ""; };
export const onUnauthorized = (fn: (() => void) | null) => { unauthorizedHandler = fn; };
export const setApiBase = (b: string) => { apiBase = b.replace(/\/+$/, ""); };
export const getApiBase = () => apiBase;

/** 로그인 절차 자체의 401(비밀번호 오류 등)은 "세션 끝남"이 아니므로 로그인 화면으로 보내지 않는다. */
const AUTH_STEP = /\/auth\/(login|mfa)$/;

/** `/`로 시작하면 서버 루트 기준 그대로, 아니면 apiBase 뒤에 붙인다. */
export function resolveUrl(path: string): string {
  if (/^https?:\/\//.test(path)) return path;
  if (path.startsWith("/")) return path;
  return `${apiBase}/${path}`;
}

async function toError(res: Response): Promise<ApiError> {
  let body: { code?: string; message?: string; errors?: ServerFieldError[] } & Record<string, unknown> = {};
  try { const j = await res.json(); if (j && typeof j === "object") body = j; } catch { /* 본문이 JSON이 아님 */ }
  const fallback = res.status >= 500 ? "서버에서 오류가 났습니다." : `요청을 처리하지 못했습니다. (${res.status})`;
  return new ApiError(res.status, body.code ?? "error", body.message ?? fallback, body.errors ?? [], body);
}

async function raw(method: string, path: string, body?: unknown): Promise<Response> {
  const url = resolveUrl(path);
  const headers: Record<string, string> = {};
  const isForm = typeof FormData !== "undefined" && body instanceof FormData;
  if (body !== undefined && !isForm) headers["Content-Type"] = "application/json";
  if (method !== "GET" && csrfToken) headers["X-CSRF-Token"] = csrfToken;
  let res: Response;
  try {
    res = await fetch(url, { method, headers, credentials: "include", body: body === undefined ? undefined : isForm ? (body as FormData) : JSON.stringify(body) });
  } catch {
    throw new ApiError(0, "network", "서버에 연결하지 못했습니다.");
  }
  if (!res.ok) {
    if (res.status === 401 && !AUTH_STEP.test(url.split("?")[0] ?? "")) unauthorizedHandler?.();
    throw await toError(res);
  }
  return res;
}

export async function api<T = unknown>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await raw(method, path, body);
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

export const upload = <T>(path: string, form: FormData) => api<T>("POST", path, form);
export const del = <T>(path: string) => api<T>("DELETE", path);
export const get = <T>(path: string) => api<T>("GET", path);
export const post = <T>(path: string, body?: unknown) => api<T>("POST", path, body ?? {});

export function qs(params: Record<string, unknown>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    sp.set(k, typeof v === "object" ? JSON.stringify(v) : String(v));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

/** base64로 온 파일 내용(액션 응답의 `result.data_b64`)을 브라우저 내려받기로 넘긴다. */
export function saveBase64File(name: string, b64: string, type = "application/octet-stream"): void {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([bytesFromBase64(b64) as BlobPart], { type }));
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
}

/** 파일을 받아 브라우저 내려받기로 넘긴다(엑셀). */
export async function download(path: string, fallbackName: string): Promise<void> {
  const res = await raw("GET", path);
  const blob = await res.blob();
  const cd = res.headers.get("Content-Disposition") ?? "";
  const m = /filename\*=UTF-8''([^;]+)/i.exec(cd) ?? /filename="?([^";]+)"?/i.exec(cd);
  const name = m?.[1] ? decodeURIComponent(m[1]) : fallbackName;
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
}
