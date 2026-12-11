// POP API 호출 래퍼 (/api/v1/pop/…).
// 단말 키(쿠키 pop_term)와 POP 세션(쿠키 pop_sess)은 둘 다 HttpOnly 쿠키라 화면 코드는 값을 읽지 못한다(01 7.4·7.5절).
// 그래서 헤더에 싣는 것이 없고 credentials: "include"만 쓴다. 관리 화면의 세션·CSRF와 섞지 않는다.

export class PopApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public extra: Record<string, unknown> = {},
  ) {
    super(message);
  }
}

const BASE = "/api/v1/pop";

let unauthorizedHandler: ((e: PopApiError) => void) | null = null;
/** 단말 키 없음(401 term_unknown)·정지(403 term_stopped)·세션 끝남(401)을 앱 맨 위에서 한 번에 받는다. */
export const onPopUnauthorized = (fn: ((e: PopApiError) => void) | null) => { unauthorizedHandler = fn; };

async function toError(res: Response): Promise<PopApiError> {
  let body: { code?: string; message?: string; [k: string]: unknown } = {};
  try { body = await res.json(); } catch { /* JSON이 아닌 본문 */ }
  const { code, message, ...extra } = body;
  const fallback = res.status >= 500 ? "서버에서 오류가 났습니다." : `요청을 처리하지 못했습니다. (${res.status})`;
  return new PopApiError(res.status, code ?? "error", message ?? fallback, extra);
}

/** 호출 선택 사항. `poll`: 타이머가 부르는 주기적 읽기(GET만). 서버가 "화면 입력"으로 세지 않는다(헤더 `X-Pop-Poll: 1`, 01 7.5절). */
export interface PopCallOpts { poll?: boolean }

export async function popApi<T = unknown>(method: string, path: string, body?: unknown, opts?: PopCallOpts): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (opts?.poll && method === "GET") headers["X-Pop-Poll"] = "1";
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      method,
      credentials: "include",
      cache: "no-store",
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new PopApiError(0, "network", "서버에 연결하지 못했습니다.");
  }
  if (!res.ok) {
    const err = await toError(res);
    // 단말 상태 조회(`/terminal`)의 401·403은 PopApp이 직접 받아 화면을 정한다. 여기서 다시 알리면
    // 알림 → 다시 읽기 → 401 → 알림이 끝없이 돈다(미등록 단말에서 초당 수십 번 호출).
    const selfHandled = path.startsWith("/auth/login") || path === "/terminal" || path.startsWith("/terminal?") || path.startsWith("/terminal/enroll");
    if ((res.status === 401 || err.code === "term_stopped") && !selfHandled) unauthorizedHandler?.(err);
    throw err;
  }
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

export const popGet = <T>(path: string, opts?: PopCallOpts) => popApi<T>("GET", path, undefined, opts);
export const popPost = <T>(path: string, body?: unknown) => popApi<T>("POST", path, body ?? {});

export function popQs(params: Record<string, unknown>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    sp.set(k, typeof v === "object" ? JSON.stringify(v) : String(v));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

// ---- 응답 모양 (설계서가 필드까지는 정하지 않아 화면이 필요한 만큼만 정했다. 백엔드가 맞춘다) ----

export interface PopWorker {
  worker_seq: number;
  emp_no: string;
  name: string;
  /** 작업자가 가진 기능코드 (예: TR.POP.LOOKUP, POP.PIN.UNLOCK). 버튼 보이기용이고 막는 것은 서버다. */
  funcs: string[];
  /** 임시 PIN이면 true → P01-03 강제 */
  must_change_pin: boolean;
  /** 다른 작업반 작업자가 지원으로 로그인했는지 */
  other_crew?: boolean;
}

export interface PopTerminal {
  company_name: string;
  plant: { plant_seq: number; plant_cd?: string; name: string };
  crew: { crew_seq: number; crew_cd?: string; name: string; wc_name?: string; leader_name?: string };
  term: { term_seq: number; term_no: string; status: string; key_expire_days?: number | null };
  /** 서버의 오늘(YYYY-MM-DD)·지금(시간대 없는 일시). 화면의 "오늘"·"지금"이 따른다. 시연 기준일로 옮겨진 날짜다. */
  server_today?: string;
  server_now?: string;
  /** 오늘(근무일) YYYY-MM-DD, 요일 */
  today: string;
  weekday: string;
  shift: { kind: string; start_time?: string; elapsed_min?: number; label?: string } | null;
  notice: { unread: number; latest?: string | null };
  /** 무입력 자동 로그아웃 분(pop.idle_logout_min) */
  idle_logout_min: number;
  /** 로그인한 작업자. 로그인 전이면 null */
  worker: PopWorker | null;
  /** 작업반 명단(오늘) — 사번·이름 버튼 목록 */
  roster: { emp_no: string; name: string }[];
  /** 이 단말에 최근 로그인한 작업자 세 명 */
  recent: { emp_no: string; name: string }[];
}

export type LoginResp =
  | { next: "done"; worker: PopWorker }
  | { next: "pin_change"; worker: PopWorker }
  | { next: "confirm_other_crew"; message: string };

/** GET /notices의 한 줄 (작업반 알림, 01 7.12절) */
export interface PopNotice {
  item_seq: number;
  rule_cd: string;
  rule_name?: string | null;
  text: string;
  importance?: string | null;
  created_at?: string | null;
  read_at?: string | null;
  read_by_name?: string | null;
}

/** GET /auth/pin-locked의 한 줄 (반장의 PIN 잠금 해제) */
export interface PopLockedWorker {
  worker_seq: number;
  emp_no: string;
  name: string;
  locked_at?: string | null;
  fail_count: number;
}

export interface PopDocRev {
  rev_seq: number;
  doc_kind: string;
  doc_no: string;
  title: string;
  rev: string;
  effective_date: string;
  sec_grade: string;
  page_count: number;
  /** 도면의 시트 이름들(없으면 쪽만) */
  sheets?: string[];
  /** 허용 · 발췌본 · 거부 (can_view_doc의 결과) */
  view_result: "허용" | "발췌본" | "거부";
  reason?: string;
  /** 서버가 그림에 넣는 워터마크 문구. 화면은 이 문구를 한 번 더 덮는다 */
  watermark?: string;
}
