// 가짜 서버: 백엔드 없이 화면 틀을 돌려 보기 위해 fetch를 가로챈다. VITE_MOCK=1로 개발 서버를 띄웠을 때만 불러온다.
// 규격(plant/docs/화면-정의-규격.md)의 응답 모양을 흉내 낼 뿐이고, 업무 규칙은 화면 틀을 시험할 만큼만 넣었다.
import type { Field, Json, MenuNode, ProcMenu, ScreenAuth, ServerFieldError } from "../api/types";
import { MAJOR, MOCK_SCREENS } from "./screens";

interface Resp { status: number; body?: unknown; headers?: Record<string, string>; blob?: Blob }
const ok = (body: unknown): Resp => ({ status: 200, body });
const fail = (status: number, code: string, message: string, errors?: ServerFieldError[]): Resp => ({ status, body: { code, message, errors } });

// ---- 사용자와 세션 ----
interface MockUser { user_id: string; name: string; password: string; mfa?: boolean; mustChange?: boolean; rw: boolean; amount: boolean }
const users: Record<string, MockUser> = {
  admin: { user_id: "admin", name: "김관리", password: "mock1234", rw: true, amount: true },
  viewer: { user_id: "viewer", name: "이조회", password: "mock1234", rw: false, amount: false },
  mfa: { user_id: "mfa", name: "박이중", password: "mock1234", mfa: true, rw: true, amount: true },
  temp: { user_id: "temp", name: "최임시", password: "mock1234", mustChange: true, rw: true, amount: true },
};
interface Session { user_id: string; csrf: string; step: "ready" | "mfa" | "password" }
const SKEY = "plant_mock_session";
const loadSession = (): Session | null => { try { return JSON.parse(sessionStorage.getItem(SKEY) ?? "null"); } catch { return null; } };
const saveSession = (s: Session | null) => { if (s) sessionStorage.setItem(SKEY, JSON.stringify(s)); else sessionStorage.removeItem(SKEY); };
const newToken = () => Math.random().toString(36).slice(2) + Math.random().toString(36).slice(2);

const userInfo = (u: MockUser) => ({
  user_id: u.user_id, name: u.name, dept_nm: "경영지원팀", biz_unit_seq: 1, biz_unit_nm: "본사",
  dept_seq: 5, dept_cd: "D500", emp_seq: 11, emp_no: "E0011", emp_nm: u.name,
});

// ---- 코드와 코드도움 ----
interface Minor { major: string; minor_cd: string; minor_nm: string; sort_order: number; remark: string; dic_nm: string; use_yn: boolean; purchase_yn?: boolean; outsrc_yn?: boolean }
const majors: Record<string, string> = {
  [MAJOR.domestic]: "국내외구분", [MAJOR.state]: "거래상태", [MAJOR.cls]: "거래처분류", [MAJOR.kind]: "거래처종류", [MAJOR.bulk]: "대량시험(가짜)",
};
const minors: Minor[] = [];
const addMinor = (major: string, nm: string) => {
  const n = minors.filter((m) => m.major === major).length + 1;
  minors.push({ major, minor_cd: major + String(n).padStart(3, "0"), minor_nm: nm, sort_order: n, remark: "", dic_nm: "", use_yn: true });
};
["국내", "국외"].forEach((n) => addMinor(MAJOR.domestic, n));
["거래중", "거래중지"].forEach((n) => addMinor(MAJOR.state, n));
["일반", "사내협력사", "검사용역"].forEach((n) => addMinor(MAJOR.cls, n));
["매출처", "매입처", "외주처"].forEach((n) => addMinor(MAJOR.kind, n));
for (let i = 1; i <= 3000; i++) addMinor(MAJOR.bulk, `시험코드 ${i}`);
const codeName = (cd: unknown) => minors.find((m) => m.minor_cd === cd)?.minor_nm;
const DOMESTIC = MAJOR.domestic + "001";

const depts = [
  { dept_seq: 1, dept_cd: "D100", dept_nm: "영업팀" }, { dept_seq: 2, dept_cd: "D200", dept_nm: "구매팀" },
  { dept_seq: 3, dept_cd: "D300", dept_nm: "생산관리팀" }, { dept_seq: 4, dept_cd: "D400", dept_nm: "품질팀" },
  { dept_seq: 5, dept_cd: "D500", dept_nm: "경영지원팀" }, { dept_seq: 6, dept_cd: "D600", dept_nm: "설계팀" },
];
const emps = [
  { emp_seq: 11, emp_no: "E0011", emp_nm: "김관리", dept_seq: 5, dept_nm: "경영지원팀" }, { emp_seq: 12, emp_no: "E0012", emp_nm: "정영업", dept_seq: 1, dept_nm: "영업팀" },
  { emp_seq: 13, emp_no: "E0013", emp_nm: "오영업", dept_seq: 1, dept_nm: "영업팀" }, { emp_seq: 14, emp_no: "E0014", emp_nm: "한구매", dept_seq: 2, dept_nm: "구매팀" },
  { emp_seq: 15, emp_no: "E0015", emp_nm: "서품질", dept_seq: 4, dept_nm: "품질팀" }, { emp_seq: 16, emp_no: "E0016", emp_nm: "윤설계", dept_seq: 6, dept_nm: "설계팀" },
];

// ---- 거래처 ----
interface Cust { head: Json; kinds: Json[]; contacts: Json[]; nextSerl: number }
const custs = new Map<number, Cust>();
let custSeq = 0;
let stamp = 0;
const nowStamp = () => `2026-12-09T09:${String(Math.floor(++stamp / 60) % 60).padStart(2, "0")}:${String(stamp % 60).padStart(2, "0")}`;

function seedCust(nm: string, biz: string, ceo: string, domestic: string, state: string, cls: string, dept: number, credit: number) {
  const seq = ++custSeq;
  const d = depts.find((x) => x.dept_seq === dept)!;
  custs.set(seq, {
    head: { cust_seq: seq, cust_no: `C${String(seq).padStart(4, "0")}`, cust_nm: nm, cust_short: nm.slice(0, 4), biz_no: biz, ceo, domestic, cust_state: state, cust_class: cls,
      currency: "KRW", country: domestic === DOMESTIC ? "대한민국" : "미국", dept_seq: dept, dept_cd: d.dept_cd, dept_nm: d.dept_nm, credit_limit: credit, tel: "02-555-01" + String(seq).padStart(2, "0"),
      email: `biz${seq}@example.test`, updated_at: nowStamp() },
    kinds: [{ serl: 1, kind: MAJOR.kind + "001", remark: "" }],
    contacts: [{ serl: 1, contact_nm: `담당 ${ceo}`, dept: "영업", title: "과장", tel: "02-555-0100", mobile: "010-0000-000" + seq, email: `c${seq}@example.test`, is_rep: true, use_yn: true }],
    nextSerl: 2,
  });
}
seedCust("한빛터빈", "1234567890", "강한빛", DOMESTIC, MAJOR.state + "001", MAJOR.cls + "001", 1, 500_000_000);
seedCust("대성정밀", "2345678901", "문대성", DOMESTIC, MAJOR.state + "001", MAJOR.cls + "002", 2, 120_000_000);
seedCust("서진금속", "3456789012", "임서진", DOMESTIC, MAJOR.state + "002", MAJOR.cls + "001", 2, 0);
seedCust("Pacific Valve Inc.", "", "John Lee", MAJOR.domestic + "002", MAJOR.state + "001", MAJOR.cls + "001", 1, 80_000_000);
seedCust("동우검사", "4567890123", "조동우", DOMESTIC, MAJOR.state + "001", MAJOR.cls + "003", 4, 30_000_000);

const withNames = (obj: Json, fields: { name: string; type: string }[]): Json => {
  const o = { ...obj };
  for (const fl of fields) if (fl.type === "code" && o[fl.name]) o[`${fl.name}_nm`] = codeName(o[fl.name]) ?? null;
  return o;
};

function bulkRows(n: number): Json[] {
  return Array.from({ length: n }, (_, i) => ({
    cust_seq: 1000 + i, cust_no: `B${String(i + 1).padStart(5, "0")}`, cust_nm: `대량시험 거래처 ${i + 1}`, biz_no: String(1000000000 + i), ceo: "시험",
    domestic: DOMESTIC, domestic_nm: "국내", cust_state: MAJOR.state + "001", cust_state_nm: "거래중", dept_nm: depts[i % 6].dept_nm,
    credit_limit: (i % 50) * 1_000_000, contact_cnt: i % 4, tel: "", email: "",
  }));
}

// ---- 라우터 ----
const AUTH = (u: MockUser): ScreenAuth => ({ can_read: true, can_rw: u.rw, can_excel: true, can_print: true, can_amount: u.amount });
const menu: MenuNode[] = [
  { id: "m1", name: "운영/기본", children: [
    { id: "BAS-002", name: "[기본] 거래처정보", children: [
      { id: "p1", name: "거래처등록", program_id: "FrmWDACust", api_prefix: "/api/v1/da/FrmWDACust", can_read: true },
      { id: "p2", name: "거래처조회", program_id: "FrmWDACustList", api_prefix: "/api/v1/da/FrmWDACustList", can_read: true },
    ] },
    { id: "OPR-002", name: "[운영] 사용자정의코드/운영정보", children: [
      // 같은 화면을 고정 조건만 달리해 두 번 둔다(모듈별 메뉴 항목)
      { id: "p3a", name: "사용자정의코드등록(거래처)", program_id: "FrmWSYMinorCode", api_prefix: "/api/v1/sy/FrmWSYMinorCode", can_read: true, cond: { major_nm: "거래처" } },
      { id: "p3b", name: "사용자정의코드등록(국내외)", program_id: "FrmWSYMinorCode", api_prefix: "/api/v1/sy/FrmWSYMinorCode", can_read: true, cond: { major_nm: "국내" } },
      { id: "p7", name: "품목등록", program_id: "FrmWDAItem", api_prefix: "/api/v1/da/FrmWDAItem", can_read: true },
      { id: "p8", name: "환경설정", program_id: "FrmWSYEnv", api_prefix: "/api/v1/sy/FrmWSYEnv", can_read: true },
      { id: "p9", name: "전자결재문서설정", program_id: "FrmWSYApprDoc", api_prefix: "/api/v1/sy/FrmWSYApprDoc", can_read: true },
    ] },
    { id: "OPR-009", name: "[운영] 연동관리", children: [
      { id: "p6", name: "예약작업등록", program_id: "FrmWIFSchedule", api_prefix: "/api/v1/ifm/FrmWIFSchedule", can_read: true, implemented: false },
      { id: "p4", name: "연동계정등록", program_id: "FrmWSYIfAccount", api_prefix: "/api/v1/sy/FrmWSYIfAccount", can_read: true },
    ] },
  ] },
  { id: "m2", name: "프로젝트", children: [
    { id: "PJT-001", name: "[PJT] 프로젝트관리", children: [
      { id: "p5", name: "프로젝트입력", program_id: "FrmWPJProject", api_prefix: "/api/v1/pj/FrmWPJProject", can_read: false },
    ] },
  ] },
];

const procMenus: ProcMenu[] = [
  {
    id: "BAS-002", name: "[기본] 거래처정보", bundle: "기본정보", main_menu: "운영/기본",
    purpose: "거래처 기준정보를 등록하고 조회한다.", overview: "거래처등록에서 만든 거래처를 거래처조회에서 찾고, 필요하면 점프로 다시 등록 화면을 연다.",
    items: [
      { serl: 1, name: "거래처등록", kind: "직접 입력", program_id: "FrmWDACust" },
      { serl: 2, name: "거래처조회", kind: "대상조회", program_id: "FrmWDACustList" },
      { serl: 3, name: "거래처 수정", kind: "점프 후 입력", program_id: "FrmWDACust" },
      { serl: 4, name: "프로젝트 현황", kind: "현황 조회", program_id: "FrmWPJProject" },
      { serl: 5, name: "예약작업", kind: "일괄 입력", program_id: "FrmWIFSchedule" },
      { serl: 6, name: "거래 추이", kind: "그래픽 조회" },
      { serl: 7, name: "코드 기준", kind: "동일 모듈", target_menu_id: "OPR-002" },
      { serl: 8, name: "구매 모듈", kind: "타 모듈", target_menu_id: "NONE-001" },
      { serl: 9, name: "신규 거래처인가", kind: "판단" },
      { serl: 10, name: "사업자등록증 확인", kind: "수작업" },
      { serl: 11, name: "거래처 목록 출력", kind: "출력" },
    ],
    links: [],
  },
  {
    id: "OPR-002", name: "[운영] 사용자정의코드/운영정보", bundle: "업무처리", main_menu: "운영/기본",
    purpose: "업무 코드를 관리한다.", overview: "대분류를 고르고 소분류를 등록한다.",
    items: [
      { serl: 1, name: "사용자정의코드등록", kind: "직접 입력", program_id: "FrmWSYMinorCode", x: 40, y: 40 },
      { serl: 2, name: "거래처 기준", kind: "동일 모듈", target_menu_id: "BAS-002", x: 320, y: 120 },
    ],
    links: [{ from: 1, to: 2, label: "참조", dashed: true }],
  },
];

const like = (text: unknown, pat: unknown) => !pat || String(text ?? "").toLowerCase().includes(String(pat).toLowerCase());
const wildcard = (text: string, pat: unknown) => {
  const p = String(pat ?? "").trim();
  if (!p) return true;
  const re = new RegExp("^" + p.split("%").map((s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join(".*") + (p.includes("%") ? "$" : ""), "i");
  return p.includes("%") ? re.test(text) : text.toLowerCase().includes(p.toLowerCase());
};

function route(method: string, path: string, query: URLSearchParams, body: Json | undefined, sess: Session | null, csrf: string | null): Resp {
  const p = path.replace(/^\/api\/v1/, "");

  // 로그인
  if (p === "/auth/login" && method === "POST") {
    const u = users[String(body?.user_id)];
    if (!u || u.password !== body?.password) return fail(401, "unauthenticated", "사용자ID 또는 비밀번호가 올바르지 않습니다.");
    const csrfToken = newToken();
    const step = u.mfa && sess?.step !== "ready" ? "mfa" : u.mustChange ? "password" : "ready";
    saveSession({ user_id: u.user_id, csrf: csrfToken, step });
    return ok({ next: step === "ready" ? "done" : step, csrf_token: csrfToken, user: userInfo(u), ...(step === "mfa" ? { sent_to: "a***@example.test" } : {}) });
  }
  if (!sess) return fail(401, "unauthenticated", "로그인이 필요합니다.");
  const user = users[sess.user_id];
  if (method !== "GET" && csrf !== sess.csrf) return fail(403, "forbidden", "CSRF 토큰이 맞지 않습니다.");

  if (p === "/auth/mfa" && method === "POST") {
    if (sess.step !== "mfa") return fail(409, "conflict", "인증 단계가 아닙니다.");
    if (body?.code !== "123456") return fail(401, "unauthenticated", "인증번호가 맞지 않습니다.");
    const step = user.mustChange ? "password" : "ready";
    saveSession({ ...sess, step });
    return ok({ next: step === "ready" ? "done" : step, csrf_token: sess.csrf });
  }
  if (p === "/auth/unlock" && method === "POST") {
    if (user.password !== body?.password) return fail(403, "forbidden", "비밀번호가 맞지 않습니다.");
    return ok({ csrf_token: sess.csrf });
  }
  if (p === "/auth/logout" && method === "POST") { saveSession(null); return ok({}); }
  if (p === "/auth/password" && method === "POST") {
    if (user.password !== body?.current_password) return fail(422, "invalid", "현재 비밀번호가 맞지 않습니다.");
    const np = String(body?.new_password ?? "");
    if (np.length < 8) return fail(422, "invalid", "새 비밀번호는 8자 이상이어야 합니다.");
    if (np === user.password) return fail(422, "invalid", "이전 비밀번호와 같은 비밀번호는 쓸 수 없습니다.");
    user.password = np; user.mustChange = false;
    saveSession({ ...sess, step: "ready" });
    return ok({});
  }
  if (p === "/auth/me" && sess.step === "password") return ok({ user: userInfo(user), csrf_token: sess.csrf, must_change_password: true });
  if (sess.step !== "ready") return fail(401, "unauthenticated", "인증을 마쳐야 합니다.");

  if (p === "/auth/me") {
    const lockMin = Number(sessionStorage.getItem("plant_mock_lock_min") ?? 15);
    return ok({ user: userInfo(user), csrf_token: sess.csrf, screen_lock_minutes: lockMin });
  }
  if (p === "/sy/menu") return ok({ menu, proc_menus: procMenus });
  let m = /^\/sy\/codes\/(\d+)$/.exec(p);
  if (m) return ok(minors.filter((x) => x.major === m![1]).map(({ minor_cd, minor_nm, sort_order, use_yn }) => ({ code: minor_cd, name: minor_nm, sort_order, use_yn: use_yn ? "Y" : "N" })));
  m = /^\/sy\/codehelp\/(\w+)$/.exec(p);
  if (m) return codeHelp(m[1], query);

  if (p === "/sy/change-log" && method === "GET") {
    const k = query.get("key");
    const c = custs.get(Number(k));
    return ok({ rows: c ? [
      { changed_at: "2026-12-09T09:01:00", changed_by: "admin", action: "수정", table: "da_cust", row_key: k, field: "cust_nm", before: "이전 이름", after: c.head.cust_nm },
      { changed_at: "2026-12-08T17:30:00", changed_by: "admin", action: "추가", table: "da_cust_person", row_key: "1", field: "contact_nm", before: null, after: "담당자" },
    ] : [] });
  }
  m = /^\/sy\/appr\/(\w+)\/(\d+)\/(submit|status)$/.exec(p);
  if (m) {
    if (m[3] === "submit") {
      const c = custs.get(Number(m[2]));
      if (c) c.head = { ...c.head, remark: "상신됨", updated_at: nowStamp() };
      return ok({ message: "결재를 상신했습니다.", open_url: "about:blank" });
    }
    return ok({
      head: { doc_type: m[1], doc_no: `C${m[2]}`, round: 1, appr_doc_no: "GW-0001", status: "결재중" },
      steps: [{ step: 1, kind: "기안", handler: "김관리", dept: "경영지원팀", status: "완료", handled_at: "2026-12-09 09:00", comment: "" },
              { step: 2, kind: "결재", handler: "이팀장", dept: "영업팀", status: "대기", handled_at: null, comment: "" }],
      doc_url: "about:blank", rounds: [1], source: "그룹웨어",
    });
  }
  m = /^\/sy\/attach(?:\/(\d+))?(?:\/(\d+))?$/.exec(p);
  if (m) return attachRoute(method, m[1] ? Number(m[1]) : null, m[2] ? Number(m[2]) : null, body);
  m = /^\/da\/(FrmWDACust|FrmWDACustList|FrmWDAItem)\/(.+)$/.exec(p) ?? /^\/sy\/(FrmWSYMinorCode|FrmWSYIfAccount|FrmWSYEnv|FrmWSYApprDoc)\/(.+)$/.exec(p);
  if (m) return screen(m[1], m[2], method, body, user);
  return fail(404, "not_found", "없는 주소입니다.");
}

// 첨부파일: 묶음 번호 → 파일 목록
interface MockFile { serl: number; name: string; size: number; grade: number; origin: number; uploader: string; uploaded_at: string; blob: Blob }
const attachGroups = new Map<number, MockFile[]>();
let attachSeq = 0;
function attachRoute(method: string, group: number | null, serl: number | null, body: Json | undefined): Resp {
  if (method === "POST" && group === null) {
    const file = body?.file as File | undefined;
    if (!file) return fail(422, "invalid", "파일이 없습니다.");
    const g = body?.group_seq ? Number(body.group_seq) : ++attachSeq + 100;
    const list = attachGroups.get(g) ?? [];
    const n = (list[list.length - 1]?.serl ?? 0) + 1;
    list.push({ serl: n, name: file.name, size: file.size, grade: Number(body?.sec_grade), origin: Number(body?.data_origin), uploader: "admin", uploaded_at: "2026-12-09T10:00:00", blob: file });
    attachGroups.set(g, list);
    return ok({ group_seq: g, serl: n });
  }
  const list = attachGroups.get(group ?? -1) ?? [];
  if (method === "GET" && serl === null) return ok({ rows: list.map(({ blob, ...r }) => { void blob; return r; }) });
  const f = list.find((x) => x.serl === serl);
  if (!f) return fail(404, "not_found", "파일이 없습니다.");
  if (method === "DELETE") { list.splice(list.indexOf(f), 1); return ok({}); }
  return { status: 200, blob: f.blob, headers: { "Content-Disposition": `attachment; filename*=UTF-8''${encodeURIComponent(f.name)}` } };
}

function codeHelp(kind: string, q: URLSearchParams): Resp {
  const text = q.get("q") ?? "";
  const ctx: Json = q.get("ctx") ? JSON.parse(q.get("ctx")!) : {};
  if (kind === "dept") {
    return ok({ columns: [{ name: "dept_cd", label: "부서코드" }, { name: "dept_nm", label: "부서명" }], rows: depts.filter((d) => like(d.dept_cd, text) || like(d.dept_nm, text)) });
  }
  if (kind === "emp") {
    return ok({
      columns: [{ name: "emp_no", label: "사원번호" }, { name: "emp_nm", label: "성명" }, { name: "dept_nm", label: "부서" }],
      rows: emps.filter((e) => (like(e.emp_no, text) || like(e.emp_nm, text)) && (!ctx.dept_seq || e.dept_seq === Number(ctx.dept_seq))),
    });
  }
  if (kind === "cust") {
    return ok({
      columns: [{ name: "cust_cd", label: "거래처코드" }, { name: "cust_nm", label: "거래처명" }],
      rows: [...custs.values()].map((c) => ({ cust_seq: c.head.cust_seq, cust_cd: c.head.cust_no, cust_nm: c.head.cust_nm })).filter((r) => like(r.cust_cd, text) || like(r.cust_nm, text)),
    });
  }
  return fail(404, "not_found", "알 수 없는 코드도움 종류입니다.");
}

function screen(pid: string, rest: string, method: string, body: Json | undefined, user: MockUser): Resp {
  const def = MOCK_SCREENS[pid];
  if (rest === "def") return ok({ def, auth: AUTH(user) });
  if (method !== "GET" && !user.rw && (rest === "save" || rest === "delete" || rest.startsWith("actions/"))) return fail(403, "forbidden", "이 화면의 쓰기 권한이 없습니다.");

  if (rest === "excel") {
    const csv = "﻿거래처코드,거래처명\n" + [...custs.values()].map((c) => `${c.head.cust_no},${c.head.cust_nm}`).join("\n");
    return { status: 200, blob: new Blob([csv], { type: "text/csv" }), headers: { "Content-Disposition": `attachment; filename*=UTF-8''${encodeURIComponent(def.name + ".csv")}` } };
  }
  if (pid === "FrmWDACust") return custScreen(rest, body, user);
  if (pid === "FrmWDACustList") return custListScreen(rest, body, user);
  if (pid === "FrmWDAItem") return itemScreen(rest, body);
  if (pid === "FrmWSYIfAccount") return ifAccountScreen(rest, body);
  if (pid === "FrmWSYEnv") return envScreen(rest, body);
  if (pid === "FrmWSYApprDoc") return apprDocScreen(rest, body);
  return minorScreen(rest, body);
}

// 거래처등록
function custScreen(rest: string, body: Json | undefined, user: MockUser): Resp {
  const def = MOCK_SCREENS.FrmWDACust;
  const headFields = def.head!.fields;
  const kindFields = def.sheets![0].columns;
  const present = (c: Cust): Json => ({
    head: withNames(c.head, headFields),
    sheets: { kinds: { rows: c.kinds.map((r) => withNames(r, kindFields)) }, contacts: { rows: c.contacts.map((r) => ({ cust_seq: c.head.cust_seq, ...r })) } },
  });
  if (rest === "query") {
    const cond = (body?.cond ?? {}) as Json;
    const key = body?.key as Json | undefined;
    let found: Cust | undefined;
    if (key?.cust_seq) found = custs.get(Number(key.cust_seq));
    else found = [...custs.values()].find((c) => like(c.head.cust_nm, cond.cust_nm) && like(c.head.biz_no, cond.biz_no));
    return ok(found ? present(found) : { head: null, sheets: { kinds: { rows: [] }, contacts: { rows: [] } } });
  }
  if (rest === "save") {
    const head = (body?.head ?? {}) as Json;
    const sheets = (body?.sheets ?? {}) as Record<string, Json[]>;
    const errors: ServerFieldError[] = [];
    const isNew = head._state === "A";
    const cur = isNew ? undefined : custs.get(Number(head.cust_seq));
    if (!isNew && !cur) return fail(409, "conflict", "문서가 이미 삭제되었습니다.");
    if (cur && head.updated_at && head.updated_at !== cur.head.updated_at) return fail(409, "conflict", "다른 사람이 먼저 고쳤습니다. 다시 조회한 뒤 고치세요.");
    if (!String(head.cust_nm ?? "").trim()) errors.push({ block: "head", field: "cust_nm", message: "거래처명은 필수입니다." });
    if (head.domestic === DOMESTIC && !String(head.biz_no ?? "").trim()) errors.push({ block: "head", field: "biz_no", message: "국내 거래처는 사업자번호가 필수입니다." });
    sheets.contacts?.forEach((r, i) => { if (r._state !== "D" && !String(r.contact_nm ?? "").trim()) errors.push({ block: "contacts", row: i, field: "contact_nm", message: "담당자명은 필수입니다." }); });
    sheets.kinds?.forEach((r, i) => { if (r._state !== "D" && !r.kind) errors.push({ block: "kinds", row: i, field: "kind", message: "거래처종류는 필수입니다." }); });
    // 거래처종류가 하나 이상 있어야 한다(설계서 5.52 규칙). 칸이 아닌 문서 전체의 오류.
    const kindsAfter = [...(cur?.kinds ?? [])].filter((r) => !sheets.kinds?.some((x) => x._state === "D" && x.serl === r.serl)).length + (sheets.kinds?.filter((x) => x._state === "A").length ?? 0);
    if (kindsAfter < 1) errors.push({ block: "head", message: "거래처종류가 하나 이상 있어야 합니다." });
    if (errors.length) return fail(422, "invalid", "입력값을 확인하세요.", errors);

    let c = cur;
    if (!c) {
      const seq = ++custSeq;
      c = { head: { cust_seq: seq, cust_no: `C${String(seq).padStart(4, "0")}` }, kinds: [], contacts: [], nextSerl: 1 };
      custs.set(seq, c);
    }
    const { _state, ...rest2 } = head; void _state;
    c.head = { ...c.head, ...rest2, cust_seq: c.head.cust_seq, cust_no: c.head.cust_no, updated_at: nowStamp() };
    for (const [sid, list] of [["kinds", c.kinds], ["contacts", c.contacts]] as const) {
      for (const r of sheets[sid] ?? []) {
        const { _state: st, ...data } = r;
        if (st === "A") list.push({ ...data, serl: c.nextSerl++ });
        else if (st === "U") { const i = list.findIndex((x) => x.serl === data.serl); if (i >= 0) list[i] = { ...list[i], ...data }; }
        else if (st === "D") { const i = list.findIndex((x) => x.serl === data.serl); if (i >= 0) list.splice(i, 1); }
      }
    }
    return ok({ key: { cust_seq: c.head.cust_seq }, message: "저장했습니다." });
  }
  if (rest === "delete") {
    custs.delete(Number((body?.key as Json)?.cust_seq));
    return ok({ message: "삭제했습니다." });
  }
  if (rest === "actions/stop") {
    const c = custs.get(Number((body?.key as Json)?.cust_seq));
    if (!c) return fail(409, "conflict", "문서가 없습니다.");
    if (String((body?.params as Json)?.reason) === "불가") return fail(422, "invalid", "사유를 확인하세요.", [{ block: "params", field: "reason", message: "이 사유는 쓸 수 없습니다." }]);
    if (c.head.cust_state === MAJOR.state + "002") return fail(409, "conflict", "이미 거래중지된 거래처입니다.");
    c.head = { ...c.head, cust_state: MAJOR.state + "002", updated_at: nowStamp() };
    return ok({ message: `거래중지로 바꿨습니다. (사유: ${(body?.params as Json)?.reason})` });
  }
  if (rest === "actions/submit") {
    // 새 탭을 열면서 원래 문서의 상태도 바뀌는 경우(결재상신 흉내)
    const c = custs.get(Number((body?.key as Json)?.cust_seq));
    if (c) c.head = { ...c.head, remark: "상신됨", updated_at: nowStamp() };
    return ok({ message: "상신했습니다.", open_url: "about:blank" });
  }
  if (rest === "actions/add_contact") return ok({ message: "담당자 샘플 행을 붙였습니다. 저장하면 반영됩니다.", rows: { contacts: [{ contact_nm: "샘플 담당자", title: "사원", use_yn: true }] } });
  if (rest === "jump/to_list") {
    const src = ((body?.rows ?? []) as Json[])[0] ?? {};
    return ok({ program_id: "FrmWDACustList", cond: { cust_nm: src.cust_nm } }); // ③ 조건을 채워 바로 조회
  }
  if (rest === "actions/fill_dept") {
    // send로 온 머리·시트 값(저장 전 값)을 쓰고 patch로 돌려준다. 화면 틀이 키(cust_seq, serl)가 같은 행을 고친 행으로 바꾼다
    const c = custs.get(Number((body?.key as Json)?.cust_seq));
    if (!c) return fail(409, "conflict", "문서가 없습니다.");
    const h = (body?.head ?? {}) as Json;
    const short = String(h.cust_short ?? "").trim() || String(h.cust_nm ?? "").slice(0, 4);
    const sent = ((body?.sheets as Record<string, Json[]> | undefined)?.contacts ?? []).length;
    return ok({
      message: `약명과 담당자 ${c.contacts.length}명의 부서를 채웠습니다(보낸 바뀐 행 ${sent}개). 저장하면 반영됩니다.`,
      patch: { head: { cust_short: short }, sheets: { contacts: c.contacts.map((r) => ({ cust_seq: c.head.cust_seq, serl: r.serl, dept: short })) } },
    });
  }
  if (rest === "actions/open_list") return ok({ message: "거래처조회를 엽니다.", open: { program_id: "FrmWDACustList", key: {} } });
  void user;
  return fail(404, "not_found", "없는 주소입니다.");
}

// 거래처조회
function custListScreen(rest: string, body: Json | undefined, user: MockUser): Resp {
  const sheetFields = MOCK_SCREENS.FrmWDACustList.sheets![0].columns;
  const mask = (r: Json): Json => (user.amount ? r : { ...r, credit_limit: null });
  if (rest === "query") {
    const cond = (body?.cond ?? {}) as Json;
    if (cond.reg_from && cond.reg_to && String(cond.reg_from) > String(cond.reg_to)) {
      return fail(422, "invalid", "등록일 범위가 거꾸로입니다.", [{ block: "cond", field: "reg_to", message: "시작일보다 빠를 수 없습니다." }]);
    }
    let rows: Json[];
    if (cond.cust_nm === "대량") rows = bulkRows(5000);
    else {
      rows = [...custs.values()].filter((c) => like(c.head.cust_nm, cond.cust_nm) && like(c.head.biz_no, cond.biz_no)
        && (!cond.domestic || c.head.domestic === cond.domestic) && (!cond.cust_state || c.head.cust_state === cond.cust_state)
        && (!cond.cust_class || c.head.cust_class === cond.cust_class) && (!cond.dept_seq || c.head.dept_seq === cond.dept_seq))
        .map((c) => ({ ...c.head, contact_cnt: c.contacts.length }));
    }
    rows = rows.map((r) => mask(withNames(r, sheetFields)));
    const total: Json = { cust_nm: `합계 (${rows.length.toLocaleString()}건)`, contact_cnt: rows.reduce((s, r) => s + Number(r.contact_cnt ?? 0), 0),
      credit_limit: user.amount ? rows.reduce((s, r) => s + Number(r.credit_limit ?? 0), 0) : null };
    return ok({ head: null, sheets: { sheet1: { rows, total } } });
  }
  if (rest === "jump/to_cust") {
    // 조회 화면에서 행을 골라 있는 문서를 연다: 키로 조회
    const src = ((body?.rows ?? []) as Json[])[0] ?? {};
    return ok({ program_id: "FrmWDACust", key: { cust_seq: src.cust_seq } });
  }
  if (rest === "jump/to_cust_new") {
    const src = ((body?.rows ?? []) as Json[])[0] ?? {};
    // 원천 행의 값을 새 거래처 문서의 머리에 옮긴다. 저장은 대상 화면(거래처등록)이 한다.
    return ok({
      program_id: "FrmWDACust",
      init: {
        head: { cust_nm: src.cust_nm, biz_no: src.biz_no, ceo: src.ceo, domestic: src.domestic, domestic_nm: src.domestic_nm, cust_state: MAJOR.state + "001", cust_state_nm: "거래중" },
        sheets: { kinds: [{ kind: MAJOR.kind + "001", kind_nm: "매출처" }] },
      },
    });
  }
  return fail(404, "not_found", "없는 주소입니다.");
}

// 사용자정의코드등록: 왼쪽 대분류(majors) 목록, 대분류를 고르면 오른쪽 소분류(minors)와 그 대분류의 추가 열
const EXTRA_COLS: Record<string, Field[]> = {
  [MAJOR.cls]: [{ name: "purchase_yn", label: "구매여부", type: "check" }],
  [MAJOR.kind]: [{ name: "outsrc_yn", label: "외주여부", type: "check" }, { name: "phantom", label: "phantom Item", type: "text" }],
};
function minorScreen(rest: string, body: Json | undefined): Resp {
  const baseCols = MOCK_SCREENS.FrmWSYMinorCode.sheets![1].columns;
  const toRow = (x: Minor): Json => ({ ...x });
  if (rest === "query") {
    const cond = (body?.cond ?? {}) as Json;
    const key = body?.key as Json | undefined;
    if (key?.major) {
      const major = String(key.major);
      // 고른 대분류의 소분류와, 그 대분류에 따른 열. 왼쪽 시트(majors)는 응답에 싣지 않는다.
      return ok({ head: null, sheets: { minors: { rows: minors.filter((x) => x.major === major).map(toRow), columns: [...baseCols, ...(EXTRA_COLS[major] ?? [])] } } });
    }
    const rows = Object.entries(majors).filter(([, nm]) => wildcard(nm, cond.major_nm)).map(([major, major_nm]) => ({ major, major_nm }));
    return ok({ head: null, sheets: { majors: { rows } } });
  }
  if (rest === "save") {
    const sheets = (body?.sheets ?? {}) as Record<string, Json[]>;
    const list = sheets.minors ?? [];
    const errors: ServerFieldError[] = [];
    list.forEach((r, i) => {
      if (r._state === "D") return;
      if (!String(r.minor_nm ?? "").trim()) errors.push({ block: "minors", row: i, field: "minor_nm", message: "소분류명은 필수입니다." });
      if (r._state === "A" && !majors[String(r.major ?? "")]) errors.push({ block: "minors", row: i, field: "major", message: "없는 대분류코드입니다." });
    });
    if (errors.length) return fail(422, "invalid", "입력값을 확인하세요.", errors);
    for (const r of list) {
      if (r._state === "D" && ["2001", "2002"].includes(String(r.major))) {
        // 다른 테이블이 쓰는 소분류는 지울 수 없다(설계서 5.26 규칙)
        return fail(409, "conflict", `'${r.minor_nm}'은(는) 다른 곳에서 쓰고 있어 지울 수 없습니다. 사용여부만 끄세요.`);
      }
    }
    for (const r of list) {
      const { _state, ...data } = r;
      if (_state === "A") {
        addMinor(String(data.major), String(data.minor_nm));
        Object.assign(minors[minors.length - 1], { ...data, minor_cd: minors[minors.length - 1].minor_cd, use_yn: data.use_yn !== false });
      } else if (_state === "U") {
        const t = minors.find((x) => x.minor_cd === data.minor_cd);
        if (t) Object.assign(t, data);
      } else if (_state === "D") {
        const i = minors.findIndex((x) => x.minor_cd === data.minor_cd);
        if (i >= 0) minors.splice(i, 1);
      }
    }
    return ok({ key: {}, message: "저장했습니다." });
  }
  return fail(404, "not_found", "없는 주소입니다.");
}

// 연동계정등록
interface Acct { acct_seq: number; system_nm: string; direction: string; account_id: string; key_last4: string; allowed: string; use_yn: boolean }
const accts: Acct[] = [
  { acct_seq: 1, system_nm: "그룹웨어", direction: "recv", account_id: "gw-to-erp", key_last4: "", allowed: "IF-GW-03", use_yn: true },
  { acct_seq: 2, system_nm: "MES", direction: "send", account_id: "erp-to-mes", key_last4: "9f2a", allowed: "IF-MES-01,IF-MES-02", use_yn: true },
];
function ifAccountScreen(rest: string, body: Json | undefined): Resp {
  if (rest === "query") return ok({ head: null, sheets: { accounts: { rows: accts.filter((a) => like(a.system_nm, ((body?.cond ?? {}) as Json).system_nm)) } } });
  if (rest === "save") {
    const list = ((body?.sheets as Record<string, Json[]>)?.accounts ?? []) as Json[];
    const errors: ServerFieldError[] = [];
    list.forEach((r, i) => { if (r._state !== "D" && !String(r.account_id ?? "").trim()) errors.push({ block: "accounts", row: i, field: "account_id", message: "계정ID는 필수입니다." }); });
    if (errors.length) return fail(422, "invalid", "입력값을 확인하세요.", errors);
    for (const r of list) {
      const { _state, ...d } = r;
      if (_state === "A") accts.push({ ...(d as unknown as Acct), acct_seq: Math.max(0, ...accts.map((a) => a.acct_seq)) + 1, key_last4: "" });
      else if (_state === "U") Object.assign(accts.find((a) => a.acct_seq === d.acct_seq) ?? {}, d, { key_last4: accts.find((a) => a.acct_seq === d.acct_seq)?.key_last4 });
      else if (_state === "D") accts.splice(accts.findIndex((a) => a.acct_seq === d.acct_seq), 1);
    }
    return ok({ key: {}, message: "저장했습니다." });
  }
  const row = (rows: Json[] | undefined) => accts.find((a) => a.acct_seq === (rows?.[0] as Json | undefined)?.acct_seq);
  if (rest === "actions/issue") {
    const a = row(body?.rows as Json[]);
    if (!a) return fail(409, "conflict", "계정이 없습니다.");
    const key = "onk_" + newToken().slice(0, 28);
    a.key_last4 = key.slice(-4);
    return ok({ message: "인증키를 발급했습니다.", show: [{ label: "인증키", value: key, copy: true }] });
  }
  if (rest === "actions/input_key") {
    const a = row(body?.rows as Json[]);
    const k = String(((body?.params ?? {}) as Json).auth_key ?? "");
    if (k.length < 8) return fail(422, "invalid", "인증키를 확인하세요.", [{ block: "params", field: "auth_key", message: "인증키는 8자 이상이어야 합니다." }]);
    if (a) a.key_last4 = k.slice(-4);
    return ok({ message: "인증키를 입력했습니다." });
  }
  return fail(404, "not_found", "없는 주소입니다.");
}

// 품목등록
const items = new Map<number, { head: Json; vendors: Json[]; next: number }>();
items.set(1, { head: { item_seq: 1, item_no: "I0001", item_nm: "볼트 M10", spec: "SUS304", sale_unit: "EA", sale_price: "1500", buy_unit: "EA", lead_days: 7, sec_grade: "2", updated_at: "2026-12-09T09:00:00" }, vendors: [{ serl: 1, vend_nm: "대성정밀", price: "900" }], next: 2 });
function itemScreen(rest: string, body: Json | undefined): Resp {
  if (rest === "query") {
    const key = body?.key as Json | undefined;
    const cond = (body?.cond ?? {}) as Json;
    const it = key?.item_seq ? items.get(Number(key.item_seq)) : [...items.values()].find((x) => like(x.head.item_nm, cond.item_nm));
    return ok(it ? { head: it.head, sheets: { vendors: { rows: it.vendors } } } : { head: null, sheets: { vendors: { rows: [] } } });
  }
  if (rest === "save") {
    const head = (body?.head ?? {}) as Json; const vs = ((body?.sheets as Record<string, Json[]>)?.vendors ?? []) as Json[];
    const errors: ServerFieldError[] = [];
    if (!String(head.item_nm ?? "").trim()) errors.push({ block: "head", field: "item_nm", message: "품명은 필수입니다." });
    if (Number(head.lead_days ?? 0) < 0) errors.push({ block: "head", field: "lead_days", message: "조달일수는 0 이상이어야 합니다." });
    vs.forEach((r, i) => { if (r._state !== "D" && !String(r.vend_nm ?? "").trim()) errors.push({ block: "vendors", row: i, field: "vend_nm", message: "구매처는 필수입니다." }); });
    if (errors.length) return fail(422, "invalid", "입력값을 확인하세요.", errors);
    const { _state, ...h } = head;
    let it = _state === "A" ? undefined : items.get(Number(h.item_seq));
    if (!it) { const seq = Math.max(0, ...items.keys()) + 1; it = { head: { item_seq: seq, item_no: `I${String(seq).padStart(4, "0")}` }, vendors: [], next: 1 }; items.set(seq, it); }
    it.head = { ...it.head, ...h, item_seq: it.head.item_seq, item_no: it.head.item_no, updated_at: nowStamp() };
    for (const r of vs) {
      const { _state: st, ...d } = r;
      if (st === "A") it.vendors.push({ ...d, serl: it.next++ });
      else if (st === "U") { const i = it.vendors.findIndex((x) => x.serl === d.serl); if (i >= 0) it.vendors[i] = { ...it.vendors[i], ...d }; }
      else if (st === "D") { const i = it.vendors.findIndex((x) => x.serl === d.serl); if (i >= 0) it.vendors.splice(i, 1); }
    }
    return ok({ key: { item_seq: it.head.item_seq }, message: "저장했습니다." });
  }
  if (rest === "delete") { items.delete(Number(((body?.key ?? {}) as Json).item_seq)); return ok({ message: "삭제했습니다." }); }
  return fail(404, "not_found", "없는 주소입니다.");
}

// 환경설정: 값은 종류와 상관없이 문자열(check는 "1"/"0")
const CUR = [{ value: "KRW", label: "KRW" }, { value: "USD", label: "USD" }];
const CHAN = [{ value: "mail", label: "메일" }, { value: "sms", label: "문자" }, { value: "msg", label: "메신저" }];
const envs: Json[] = [
  { env_id: 1, env_nm: "로그인 실패 허용 횟수", val_type: "int", env_val: "5", env_desc: "넘으면 계정이 잠긴다" },
  { env_id: 2, env_nm: "같은 사업자번호 허용", val_type: "check", env_val: "0", env_desc: "켜면 경고만 하고 저장한다" },
  { env_id: 3, env_nm: "기본 통화", val_type: "select", val_opts: CUR, env_val: "KRW", env_desc: "새 거래처의 기본통화" },
  { env_id: 4, env_nm: "알림 채널", val_type: "multi", val_opts: CHAN, env_val: "mail,msg", env_desc: "연동 오류를 알릴 채널" },
  { env_id: 5, env_nm: "안내 문구", val_type: "text", env_val: "", env_desc: "로그인 화면 아래 문구" },
];
function envScreen(rest: string, body: Json | undefined): Resp {
  if (rest === "query") return ok({ head: null, sheets: { envs: { rows: envs } } });
  if (rest === "save") {
    const list = ((body?.sheets as Record<string, Json[]>)?.envs ?? []) as Json[];
    for (const r of list) {
      const e = envs.find((x) => x.env_id === r.env_id);
      if (!e) continue;
      if (e.val_type === "int" && !/^\d+$/.test(String(r.env_val ?? ""))) return fail(422, "invalid", "입력값을 확인하세요.", [{ block: "envs", row: list.indexOf(r), field: "env_val", message: "숫자만 넣을 수 있습니다." }]);
      e.env_val = String(r.env_val ?? "");
    }
    return ok({ key: {}, message: "저장했습니다." });
  }
  return fail(404, "not_found", "없는 주소입니다.");
}

// 전자결재문서설정: 위 시트의 행을 고르면 아래 시트만 응답한다
const apprDocs: { doc_seq: number; doc_kind: string; use_yn: boolean; details: Json[] }[] = [
  { doc_seq: 1, doc_kind: "프로젝트 구매품의", use_yn: true, details: [{ serl: 1, program_id: "FrmWPUApproval", use_yn: true }, { serl: 2, program_id: "FrmWPUApprovalList", use_yn: true }] },
  { doc_seq: 2, doc_kind: "프로젝트 실행예산", use_yn: true, details: [{ serl: 1, program_id: "FrmWPJBudget", use_yn: true }] },
  { doc_seq: 3, doc_kind: "전표", use_yn: false, details: [] },
];
function apprDocScreen(rest: string, body: Json | undefined): Resp {
  if (rest === "query") {
    const key = body?.key as Json | undefined;
    if (key?.doc_seq) return ok({ head: null, sheets: { details: { rows: apprDocs.find((d) => d.doc_seq === Number(key.doc_seq))?.details ?? [] } } });
    return ok({ head: null, sheets: { docs: { rows: apprDocs.map(({ details, ...r }) => { void details; return r; }) } } });
  }
  if (rest === "save") return ok({ key: {}, message: "저장했습니다." });
  return fail(404, "not_found", "없는 주소입니다.");
}

// ---- fetch 가로채기 ----
export function installMock(): void {
  const real = window.fetch.bind(window);
  (window as unknown as { __plantMockHint: string }).__plantMockHint =
    "가짜 서버로 돌고 있습니다 (VITE_MOCK=1).\nadmin / mock1234  전체 권한\nviewer / mock1234  읽기 전용(금액 ***)\nmfa / mock1234  인증번호 123456\ntemp / mock1234  비밀번호 변경 강제\n거래처조회에서 거래처명에 '대량'을 넣으면 5,000행";
  window.fetch = async (input, init) => {
    const href = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const url = new URL(href, window.location.href);
    if (!url.pathname.startsWith("/api/")) return real(input, init);
    const method = (init?.method ?? "GET").toUpperCase();
    const body = init?.body instanceof FormData ? (Object.fromEntries(init.body.entries()) as Json) : init?.body ? (JSON.parse(String(init.body)) as Json) : undefined;
    const csrf = new Headers(init?.headers).get("X-CSRF-Token");
    await new Promise((r) => setTimeout(r, 60));
    const r = route(method, url.pathname, url.searchParams, body, loadSession(), csrf);
    if (r.blob) return new Response(r.blob, { status: r.status, headers: r.headers });
    return new Response(JSON.stringify(r.body ?? {}), { status: r.status, headers: { "Content-Type": "application/json", ...(r.headers ?? {}) } });
  };
}
