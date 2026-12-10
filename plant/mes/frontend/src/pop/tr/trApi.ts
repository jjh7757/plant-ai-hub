// P06-01 LOT-추적이 쓰는 POP API (06 5.17절, 9.2절 `GET /api/v1/pop/tr/lookup?code=`, 백엔드-약속 9절).
// 단말·세션 쿠키는 HttpOnly라 헤더가 없다. 번호와 상태만 오고 파일은 열지 않는다.
import { PopApiError, popGet, popQs } from "../api";

export type TrKind = "식별표" | "피스" | "생산Lot" | "이음";

export interface TagInput { wo_no: string | null; result_no: string | null; input_at: string | null }
export interface TagPieceCard {
  no: string;
  item_no: string | null;
  item_name: string | null;
  spec: string | null;
  lot_no: string | null;
  heat_no: string | null;
  /** 환경설정 tr.pop_show_cert_no가 꺼지면 null */
  cert_no: string | null;
  verify_result_name: string | null;
  status_name: string | null;
  /** 10진 문자열 */
  remain_qty: string | null;
  unit: string | null;
  location: string | null;
  /** 식별표는 null, 피스는 {tag_no(원 식별표), parent_chain[원 피스, 바로 위부터]} */
  origin: { tag_no?: string | null; parent_chain?: string[] } | string | null;
  input: TagInput | null;
  joints: string[];
}
export interface LotCard { no: string; item_no: string | null; item_name: string | null; status_name: string | null; done_at: string | null; upper_wo_no: string | null }
export interface JointBase { no: string | null; heat_no: string | null }
export interface JointCard {
  no: string;
  status_name: string | null;
  repair_rev: number | null;
  base_a: JointBase | null;
  base_b: JointBase | null;
  welders: string[];
  wps: string | null;
  last_insp_no: string | null;
  last_insp_judge: string | null;
  open_ncr_no: string | null;
}

export type LookupResp =
  | { kind: "식별표" | "피스"; no: string; card: TagPieceCard }
  | { kind: "생산Lot"; no: string; card: LotCard }
  | { kind: "이음"; no: string; card: JointCard };

export const lookup = (code: string) => popGet<LookupResp>(`/tr/lookup${popQs({ code })}`);

/** 오류 문구: 404 `not_found`·403 `other_plant`의 `message`를 그대로 보인다 */
export const errMsg = (e: unknown, fallback = "조회하지 못했습니다.") => (e instanceof PopApiError ? e.message : fallback);
