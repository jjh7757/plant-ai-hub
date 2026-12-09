// 전자결재 화면이 쓰는 요청 도우미. 공용 클라이언트(@plant/ui)는 `If-Match` 머리와 이진 응답(PDF·이미지)을 다루지 못해서
// 그 둘이 필요한 요청만 여기서 보낸다. 나머지는 공용 `get`·`post`를 쓴다.
// CSRF 토큰은 `auth/me`가 주는 값이다(공용 클라이언트가 가진 값은 밖에서 읽을 수 없다).
import { ApiError, get } from "@plant/ui";
import { API_BASE } from "../api";

let csrf: Promise<string> | null = null;

async function loadCsrf(): Promise<string> {
  const res = await fetch(`${API_BASE}/auth/me`, { credentials: "include" });
  if (!res.ok) throw new ApiError(res.status, "error", "세션을 확인하지 못했습니다.");
  const j = (await res.json()) as { csrf_token?: string };
  return j.csrf_token ?? "";
}
const token = () => (csrf ??= loadCsrf().catch((e) => { csrf = null; throw e; }));

/** `If-Match`에 싣는 문서 판. 서버는 `"3"`·`3` 모두 받는다. */
export const etagOf = (rowVer: number) => `"${rowVer}"`;

async function toError(res: Response): Promise<ApiError> {
  type E = { block?: string; row?: number | null; field?: string | null; message: string; part_no?: number; key?: string | null };
  let body: { code?: string; message?: string; errors?: E[]; items?: E[] } = {};
  try { body = await res.json(); } catch { /* JSON이 아님 */ }
  const fallback = res.status >= 500 ? "서버에서 오류가 났습니다." : `요청을 처리하지 못했습니다. (${res.status})`;
  // 본문 검사의 422는 칸 위치(`part_no`·`key`·`row`)를 `items`에 싣는다. `errors`에는 위치 없는 요약만 온다.
  return new ApiError(res.status, body.code ?? "error", body.message ?? fallback, (body.items?.length ? body.items : body.errors ?? []) as never);
}

export interface SendOpts { ifMatch?: number; form?: FormData }

/** 응답 그대로(Response)를 돌려주는 요청. 상태를 바꾸는 요청에는 CSRF 토큰을 싣는다. */
export async function sendRaw(method: string, path: string, body?: unknown, opts: SendOpts = {}): Promise<Response> {
  const url = `${API_BASE}/${path}`;
  const run = async () => {
    const headers: Record<string, string> = {};
    if (method !== "GET") headers["X-CSRF-Token"] = await token();
    if (opts.ifMatch !== undefined) headers["If-Match"] = etagOf(opts.ifMatch);
    let payload: BodyInit | undefined;
    if (opts.form) payload = opts.form;
    else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
    try {
      return await fetch(url, { method, headers, credentials: "include", body: payload });
    } catch {
      throw new ApiError(0, "network", "서버에 연결하지 못했습니다.");
    }
  };
  let res = await run();
  if (res.status === 403 && method !== "GET") { csrf = null; res = await run(); } // 토큰이 낡았을 수 있다
  if (!res.ok) {
    if (res.status === 401) get("auth/me").catch(() => {}); // 공용 클라이언트가 세션 끝남을 알아 로그인 화면으로 보낸다
    throw await toError(res);
  }
  return res;
}

/** JSON 응답을 받는 요청. */
export async function send<T>(method: string, path: string, body?: unknown, opts: SendOpts = {}): Promise<T> {
  const res = await sendRaw(method, path, body, opts);
  const text = await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

/** 이진 응답(PDF·쪽 이미지)을 Blob으로 받는다. 머리 값도 같이 돌려준다. */
export async function sendBlob(method: string, path: string, body?: unknown): Promise<{ blob: Blob; headers: Headers }> {
  const res = await sendRaw(method, path, body);
  return { blob: await res.blob(), headers: res.headers };
}

/** 오류의 서버 `errors`(조각·칸·행)를 꺼낸다. */
export interface FieldErr { block?: string; row?: number | null; field?: string; message: string; part_no?: number; key?: string }
export const fieldErrors = (e: unknown): FieldErr[] => (e instanceof ApiError ? (e.errors as unknown as FieldErr[]) ?? [] : []);
export const isConflict = (e: unknown) => e instanceof ApiError && e.status === 409;
