// 화면 정의 규격(plant/docs/화면-정의-규격.md)의 TypeScript 표현.
// 규격에 없는 이름(메뉴·로그인 응답 등)은 이 파일에서 우리가 정한 모양이고, 정한 곳마다 주석을 단다.

export type FieldType =
  | "text" | "textarea" | "int" | "qty" | "price" | "amount" | "rate"
  | "date" | "yyyymm" | "datetime" | "check" | "code" | "help" | "select" | "password" | "multi";

export interface SelectOption { value: string; label: string }

export interface Field {
  name: string;
  label: string;
  type: FieldType;
  required?: boolean;
  readonly?: boolean;
  key_edit?: boolean;
  width?: number;
  major?: string;
  help?: string;
  help_map?: Record<string, string>;
  help_ctx?: string[];
  /** 코드도움에 늘 같이 넘길 고정 인자. help_ctx의 칸 값이 같은 이름이면 그 값이 우선 */
  help_params?: Json;
  amount?: boolean;
  default?: unknown;
  options?: SelectOption[];
  hidden?: boolean;  /** 조회조건 전용: 그 탭이 열려 있을 때만 보인다(탭 id) */
  tab?: string;
  /** 시트 열 전용: 그 행의 이 칸 값이 셀의 종류(check·int·text·select·multi)다 */
  type_from?: string;
  /** type_from이 select·multi일 때 그 행의 이 칸이 선택지 `[{value,label}]` */
  options_from?: string;
  /** 화면 틀 내부용: 값을 문자열로 주고받는다(type_from으로 정해진 셀) */
  as_string?: boolean;
}

export type ButtonId = "new" | "query" | "save" | "delete_row" | "delete" | "excel" | "change_log" | (string & {});

export interface ActionDef {
  id: string;
  label: string;
  need?: "read" | "rw";
  scope?: "doc" | "rows" | "none";
  ask?: string;
  params?: Field[];
  /** 이 버튼을 누르면 요청 본문에 같이 싣는 화면의 값(규격 2.6절). 없으면 싣지 않는다 */
  send?: ("cond" | "head" | "sheets")[];
}

export interface JumpDef {
  id: string;
  label: string;
  target: string;
  /** 시트 id. "head"이면 머리 한 건을 원천 행으로 본다(규격 밖 확장). */
  from: string;
}

export interface SheetDef {
  id: string;
  label?: string;
  key?: string[];
  columns: Field[];
  editable?: boolean;
  row_add?: boolean;
  row_delete?: boolean;
  total_row?: boolean;
  /** 행을 두 번 눌렀을 때 그 행 하나로 실행할 Jump id */
  dblclick_jump?: string;
  /** 왼쪽 목록 시트: 행을 고르면 그 행의 키로 query를 다시 부른다 */
  select_query?: boolean;
}

export interface TabDef { id: string; label: string; blocks: string[]; left?: string[]; head_fields?: string[] }

/** 건수 배지: 조회 응답의 `badges[id]`가 건수이고, 누르면 `cond`를 조회조건에 덮어 다시 조회한다 */
export interface BadgeDef { id: string; label: string; cond: Record<string, unknown> }

/** 행 첨부: 시트에서 고른 행의 `key` 칸 값이 첨부 대상 문서(예: Lot)의 키이고, 묶음 키는 그 행의 `attach_group_seq` 칸이다(규격 2.5절). */
export interface RowAttachDef { sheet: string; key: string; label?: string }

export interface ScreenDef {
  program_id: string;
  name: string;
  kind: "입력" | "조회" | "처리" | "설정" | "custom";
  component?: string | null;
  buttons: ButtonId[];
  actions?: ActionDef[];
  jumps?: JumpDef[];
  cond?: Field[];
  cond_more?: Field[];
  head?: { key: string[]; fields: Field[] } | null;
  tabs?: TabDef[];
  sheets?: SheetDef[];
  attach?: boolean;
  row_attach?: RowAttachDef;
  layout?: { left: string[]; left_width?: number };
  change_log?: { tables: string[]; key: string };
  appr?: { doc_kind_cd: string; key: string };
  /** 건수 배지(조회조건 아래·시트 위 줄). 없으면 그리지 않는다 */
  badges?: BadgeDef[];
}

export interface ScreenAuth {
  can_read: boolean;
  can_rw: boolean;
  can_excel: boolean;
  can_print: boolean;
  can_amount: boolean;
}

export interface DefResponse { def: ScreenDef; auth: ScreenAuth }

export type Json = Record<string, unknown>;

export interface QueryResponse {
  head: Json | null;
  sheets: Record<string, { rows: Json[]; total?: Json; columns?: Field[] }>;
  /** 건수 배지의 건수 `{배지 id: 건수}` */
  badges?: Record<string, number>;
}

export interface SaveResponse { key: Json; message?: string; show?: ShowValue[] }

export interface ShowValue { label: string; value: string; copy?: boolean }

/** 처리 응답으로 화면의 값을 바꾼다(규격 2.6절). 시트 행은 키 칸으로 화면의 행을 찾는다. */
export interface ActionPatch {
  head?: Json;
  sheets?: Record<string, Json[]>;
}

export interface ActionResponse {
  message?: string;
  show?: ShowValue[];
  rows?: Record<string, Json[]>;
  patch?: ActionPatch;
  result?: Json;
  open?: { program_id: string; key?: Json };
  open_url?: string;
}

/** ① init: 새 문서를 채워 연다. ② key: 있는 문서를 조회해 연다. */
export interface JumpResponse {
  program_id: string;
  init?: { head?: Json | null; sheets?: Record<string, Json[]> };
  key?: Json;
  /** ③ 대상 화면을 열고 조회조건을 채워 바로 조회 */
  cond?: Json;
}

export interface ServerFieldError {
  block: string;
  row?: number | null;
  field?: string | null;
  message: string;
}

export interface CodeHelpResponse {
  columns: { name: string; label: string }[];
  rows: Json[];
}

export interface CodeItem { code: string; name: string; sort_order?: number; use_yn?: boolean | string }

// ---- 규격에 없어서 우리가 정한 모양 ----

/** 로그인한 사람. /auth/me 와 로그인 응답의 user. my_* 기본값에 쓰는 키를 함께 받는다. */
export interface UserInfo {
  user_id: string;
  name: string;
  dept_nm?: string;
  biz_unit_seq?: number | string;
  biz_unit_nm?: string;
  dept_seq?: number | string;
  dept_cd?: string;
  emp_seq?: number | string;
  emp_no?: string;
  emp_nm?: string;
  acc_unit_seq?: number | string;
  acc_unit_cd?: string;
  acc_unit_nm?: string;
  /** 서버의 오늘(`YYYY-MM-DD`). 기본값 `today`·`this_month`가 쓴다. 없으면 브라우저 날짜. */
  today?: string;
  [key: string]: unknown;
}

/** 메뉴 노드: 대메뉴 → 프로세스 메뉴(폴더) → 화면. 화면 노드만 program_id를 가진다. */
export interface MenuNode {
  id: string;
  name: string;
  program_id?: string;
  /** 화면 API 주소 앞부분. 없으면 상위 노드의 module로 만든다. */
  api_prefix?: string;
  module?: string;
  can_read?: boolean;
  implemented?: boolean;
  /** 고정 조건: 모든 조회 요청에 덮어 넣고 그 조건 칸은 읽기 전용 */
  cond?: Json;
  children?: MenuNode[];
}

// ---- 프로세스 메뉴 그림 (규격 2.5절) ----
export type ProcKind =
  | "직접 입력" | "대상조회" | "점프 후 입력" | "현황 조회" | "일괄 입력" | "그래픽 조회"
  | "동일 모듈" | "타 모듈" | "판단" | "수작업" | "출력";

export interface ProcItem {
  serl: number; name: string; kind: ProcKind | string;
  program_id?: string | null; target_menu_id?: string | null; tooltip?: string | null; icon?: string | null;
  x?: number | null; y?: number | null;
}
export interface ProcLink { from: number; to: number; label?: string | null; dashed?: boolean }
export interface ProcMenu {
  id: string; name: string; bundle: string; main_menu?: string; purpose?: string; overview?: string;
  items: ProcItem[]; links: ProcLink[];
}
