// 가짜 서버가 내주는 화면 정의. 항목은 설계서 01 5.52(거래처등록)·5.53(거래처조회)·5.26(사용자정의코드등록)에서 옮겼다.
// 코드 대분류 번호는 설계서에 이 값들이 없어서 가짜 서버 안에서만 쓰는 번호다.
import type { Field, ScreenDef } from "../api/types";

const f = (name: string, label: string, type: Field["type"], extra: Partial<Field> = {}): Field => ({ name, label, type, ...extra });

export const MAJOR = { domestic: "2001", state: "2002", cls: "2003", kind: "2004", bulk: "9001" } as const;

export const custDef: ScreenDef = {
  program_id: "FrmWDACust",
  name: "거래처등록",
  kind: "입력",
  component: null,
  buttons: ["new", "query", "save", "delete_row", "delete"],
  actions: [
    {
      id: "stop", label: "거래중지", need: "rw", scope: "doc", ask: "이 거래처를 거래중지로 바꾸시겠습니까?",
      params: [f("reason", "중지 사유", "text", { required: true }), f("stop_date", "중지일", "date", { default: "today" })],
    },
    { id: "add_contact", label: "담당자 샘플 추가", need: "rw", scope: "doc" },
    { id: "open_list", label: "거래처조회 열기", need: "read", scope: "none" },
    // 규격 2.6절 send·patch 견본: 저장 안 된 머리·담당자 값을 보내고, 응답으로 약명과 담당자 부서를 채운다
    { id: "fill_dept", label: "담당자 부서 채우기", need: "rw", scope: "doc", send: ["head", "sheets"] },
  ],
  jumps: [{ id: "to_list", label: "거래처조회로", target: "FrmWDACustList", from: "head" }],
  cond: [f("cust_nm", "거래처명", "text"), f("biz_no", "사업자번호", "text")],
  cond_more: [],
  head: {
    key: ["cust_seq"],
    fields: [
      f("cust_seq", "거래처키", "int", { hidden: true }),
      f("updated_at", "수정일시", "datetime", { hidden: true }),
      f("attach_group_seq", "첨부묶음", "int", { hidden: true }),
      f("cust_no", "거래처코드", "text", { readonly: true }),
      f("cust_nm", "거래처명", "text", { required: true }),
      f("cust_short", "거래처약명", "text"),
      f("cust_en", "영문명", "text"),
      f("biz_no", "사업자번호", "text"),
      f("corp_no", "법인번호", "text"),
      f("ceo", "대표자", "text"),
      f("biz_type", "업태", "text"),
      f("biz_item", "종목", "text"),
      f("domestic", "국내외구분", "code", { required: true, major: MAJOR.domestic }),
      f("country", "국가", "text"),
      f("currency", "기본통화", "select", { options: [{ value: "KRW", label: "KRW" }, { value: "USD", label: "USD" }, { value: "EUR", label: "EUR" }] }),
      f("cust_class", "거래처분류", "code", { major: MAJOR.cls }),
      f("cust_state", "거래상태", "code", { required: true, major: MAJOR.state }),
      f("dept_seq", "담당부서", "help", { help: "dept" }),
      f("emp_seq", "담당자", "help", { help: "emp", help_ctx: ["dept_seq"] }),
      f("addr", "주소", "text", { width: 6 }),
      f("tel", "전화", "text"),
      f("fax", "팩스", "text"),
      f("email", "대표이메일", "text"),
      f("remark", "비고", "textarea"),
    ],
  },
  tabs: [
    { id: "t_kind", label: "거래처종류", blocks: ["kinds"] },
    { id: "t_contact", label: "담당자", blocks: ["contacts"] },
  ],
  sheets: [
    {
      id: "kinds", label: "거래처종류", key: ["cust_seq", "serl"], editable: true, row_add: true, row_delete: true, total_row: false,
      columns: [f("serl", "순번", "int", { hidden: true }), f("kind", "거래처종류", "code", { required: true, major: MAJOR.kind, width: 160 }), f("remark", "비고", "text", { width: 300 })],
    },
    {
      id: "contacts", label: "담당자", key: ["cust_seq", "serl"], editable: true, row_add: true, row_delete: true, total_row: false,
      columns: [
        f("serl", "순번", "int", { hidden: true }),
        f("contact_nm", "담당자명", "text", { required: true, width: 110 }), f("dept", "부서", "text", { width: 110, default: "@head.cust_short" }), f("title", "직위", "text", { width: 80 }),
        f("tel", "전화", "text", { width: 110 }), f("mobile", "휴대전화", "text", { width: 120 }), f("email", "이메일", "text", { width: 190 }),
        f("is_rep", "대표여부", "check"), f("use_yn", "사용여부", "check", { default: true }),
      ],
    },
  ],
  attach: true,
  change_log: { tables: ["da_cust", "da_cust_person"], key: "cust_seq" },
  appr: { doc_kind_cd: "CustReg", key: "cust_seq" },
};

export const custListDef: ScreenDef = {
  program_id: "FrmWDACustList",
  name: "거래처조회",
  kind: "조회",
  component: null,
  buttons: ["query"],
  actions: [],
  jumps: [
    { id: "to_cust", label: "거래처등록", target: "FrmWDACust", from: "sheet1" },
    { id: "to_cust_new", label: "복사해 새 거래처", target: "FrmWDACust", from: "sheet1" },
  ],
  cond: [f("cust_nm", "거래처명", "text"), f("biz_no", "사업자번호", "text")],
  cond_more: [
    f("domestic", "국내외구분", "code", { major: MAJOR.domestic }),
    f("cust_state", "거래상태", "code", { major: MAJOR.state }),
    f("cust_class", "거래처분류", "code", { major: MAJOR.cls }),
    f("dept_seq", "담당부서", "help", { help: "dept" }),
    f("reg_from", "등록일", "date"),
    f("reg_to", "등록일 끝", "date"),
  ],
  head: null,
  tabs: [],
  sheets: [
    {
      id: "sheet1", label: "거래처", key: ["cust_seq"], editable: false, row_add: false, row_delete: false, total_row: true, dblclick_jump: "to_cust",
      columns: [
        f("cust_seq", "거래처키", "int", { hidden: true }),
        f("cust_no", "거래처코드", "text", { width: 90 }), f("cust_nm", "거래처명", "text", { width: 180 }), f("biz_no", "사업자번호", "text", { width: 110 }),
        f("ceo", "대표자", "text", { width: 80 }), f("domestic", "국내외구분", "code", { major: MAJOR.domestic, width: 90 }),
        f("cust_state", "거래상태", "code", { major: MAJOR.state, width: 90 }), f("dept_nm", "담당부서", "text", { width: 110 }),
        f("credit_limit", "여신한도", "amount", { amount: true, width: 120 }), f("contact_cnt", "담당자수", "int", { width: 80 }),
        f("tel", "전화", "text", { width: 110 }), f("email", "대표이메일", "text", { width: 200 }),
      ],
    },
  ],
  attach: false,
};

// 사용자정의코드등록(전체): 왼쪽 대분류, 오른쪽 소분류(대분류에 따라 추가 열이 달라진다) — 설계서 5.26
export const minorDef: ScreenDef = {
  program_id: "FrmWSYMinorCode",
  name: "사용자정의코드등록",
  kind: "입력",
  component: null,
  buttons: ["query", "save", "delete_row"],
  actions: [],
  jumps: [],
  layout: { left: ["majors"], left_width: 300 },
  cond: [f("major_nm", "대분류명", "text", { width: 200 })],
  cond_more: [],
  head: null,
  tabs: [],
  sheets: [
    {
      id: "majors", label: "대분류", key: ["major"], editable: false, row_add: false, row_delete: false, total_row: false, select_query: true,
      columns: [f("major", "코드", "text", { width: 60 }), f("major_nm", "대분류명", "text", { width: 170 })],
    },
    {
      id: "minors", label: "소분류", key: ["minor_cd"], editable: true, row_add: true, row_delete: true, total_row: false,
      columns: [
        f("major", "대분류코드", "text", { required: true, key_edit: true, width: 90 }),
        f("minor_cd", "소분류코드", "text", { readonly: true, width: 100 }),
        f("minor_nm", "소분류명", "text", { required: true, width: 180 }),
        f("sort_order", "순서", "int", { width: 60 }),
        f("remark", "비고", "text", { width: 200 }),
        f("dic_nm", "사전명", "text", { width: 120 }),
        f("use_yn", "사용여부", "check", { default: true }),
      ],
    },
  ],
  attach: false,
};

const IFS = ["IF-GW-01", "IF-GW-02", "IF-GW-03", "IF-MES-01", "IF-MES-02", "IF-PMS-01"].map((v) => ({ value: v, label: v }));

// 연동계정등록: multi(허용인터페이스), 인증키입력(password 입력 창), 인증키발급(show: 한 번만 보여 주는 값)
export const ifAccountDef: ScreenDef = {
  program_id: "FrmWSYIfAccount", name: "연동계정등록", kind: "입력", component: null,
  buttons: ["query", "save", "delete_row"],
  actions: [
    { id: "issue", label: "인증키발급", need: "rw", scope: "rows", ask: "새 인증키를 발급할까요? 기존 키는 곧 못 쓰게 됩니다." },
    { id: "input_key", label: "인증키입력", need: "rw", scope: "rows", params: [f("auth_key", "인증키", "password", { required: true })] },
  ],
  jumps: [], cond: [f("system_nm", "상대시스템", "text")], cond_more: [], head: null, tabs: [],
  sheets: [{
    id: "accounts", label: "연동 계정", key: ["acct_seq"], editable: true, row_add: true, row_delete: true, total_row: false,
    columns: [
      f("acct_seq", "계정키", "int", { hidden: true }),
      f("system_nm", "상대시스템", "text", { required: true, width: 110 }),
      f("direction", "연동방향", "select", { required: true, width: 90, options: [{ value: "recv", label: "받음" }, { value: "send", label: "보냄" }] }),
      f("account_id", "계정ID", "text", { required: true, width: 130 }),
      f("key_last4", "인증키(끝 4자리)", "text", { readonly: true, width: 120 }),
      f("allowed", "허용인터페이스", "multi", { width: 260, options: IFS }),
      f("use_yn", "사용여부", "check", { default: true }),
    ],
  }],
  attach: false,
};

// 품목등록: 머리 항목을 탭 안에 놓는다(head_fields). 구매정보 탭은 머리 항목과 시트가 함께 있다.
export const itemDef: ScreenDef = {
  program_id: "FrmWDAItem", name: "품목등록", kind: "입력", component: null,
  buttons: ["new", "query", "save", "delete_row", "delete"], actions: [], jumps: [],
  cond: [f("item_nm", "품명", "text")], cond_more: [],
  head: { key: ["item_seq"], fields: [
    f("item_seq", "품목키", "int", { hidden: true }), f("updated_at", "수정일시", "datetime", { hidden: true }),
    f("item_no", "품번", "text", { readonly: true }), f("item_nm", "품명", "text", { required: true }), f("spec", "규격", "text"),
    f("sale_unit", "판매단위", "text"), f("sale_price", "판매단가", "price"),
    f("buy_unit", "구매단위", "text"), f("lead_days", "조달일수", "int"),
    f("sec_grade", "자료등급", "select", { options: [{ value: "1", label: "공개" }, { value: "2", label: "사내" }, { value: "3", label: "대외비" }] }),
  ] },
  tabs: [
    { id: "t_sale", label: "영업정보", blocks: [], head_fields: ["sale_unit", "sale_price"] },
    { id: "t_buy", label: "구매정보", blocks: ["vendors"], head_fields: ["buy_unit", "lead_days"] },
    { id: "t_attr", label: "자료속성", blocks: [], head_fields: ["sec_grade"] },
  ],
  sheets: [{
    id: "vendors", label: "구매처", key: ["item_seq", "serl"], editable: true, row_add: true, row_delete: true, total_row: false,
    columns: [f("serl", "순번", "int", { hidden: true }), f("vend_nm", "구매처", "text", { required: true, width: 180 }), f("price", "단가", "price", { width: 110 })],
  }],
  attach: false,
};

// 환경설정: 값 열의 종류가 행마다 다르다(type_from·options_from)
export const envDef: ScreenDef = {
  program_id: "FrmWSYEnv", name: "환경설정", kind: "설정", component: null,
  buttons: ["query", "save"], actions: [], jumps: [], cond: [], cond_more: [], head: null, tabs: [],
  sheets: [{
    id: "envs", label: "환경설정", key: ["env_id"], editable: true, row_add: false, row_delete: false, total_row: false,
    columns: [
      f("env_id", "키", "int", { hidden: true }), f("val_type", "종류", "text", { hidden: true }), f("val_opts", "선택지", "text", { hidden: true }),
      f("env_nm", "환경설정명", "text", { readonly: true, width: 220 }),
      f("env_val", "환경설정값", "text", { width: 240, type_from: "val_type", options_from: "val_opts" }),
      f("env_desc", "설명", "text", { readonly: true, width: 320 }),
    ],
  }],
  attach: false,
};

// 전자결재문서설정: 위 시트(문서 종류)를 고르면 아래 시트(상세)만 바뀐다(왼쪽 칸이 아닌 select_query)
export const apprDocDef: ScreenDef = {
  program_id: "FrmWSYApprDoc", name: "전자결재문서설정", kind: "설정", component: null,
  buttons: ["query", "save"], actions: [], jumps: [], cond: [], cond_more: [], head: null, tabs: [],
  sheets: [
    { id: "docs", label: "문서 종류", key: ["doc_seq"], editable: false, row_add: false, row_delete: false, total_row: false, select_query: true,
      columns: [f("doc_seq", "키", "int", { hidden: true }), f("doc_kind", "문서종류", "text", { width: 200 }), f("use_yn", "사용", "check")] },
    { id: "details", label: "상세(등록된 화면)", key: ["serl"], editable: true, row_add: true, row_delete: true, total_row: false,
      columns: [f("serl", "순번", "int", { hidden: true }), f("program_id", "화면", "text", { required: true, width: 200 }), f("use_yn", "사용", "check", { default: true })] },
  ],
  attach: false,
};

export const MOCK_SCREENS: Record<string, ScreenDef> = {
  FrmWDACust: custDef, FrmWDACustList: custListDef, FrmWSYMinorCode: minorDef,
  FrmWSYIfAccount: ifAccountDef, FrmWDAItem: itemDef, FrmWSYEnv: envDef, FrmWSYApprDoc: apprDocDef,
};
