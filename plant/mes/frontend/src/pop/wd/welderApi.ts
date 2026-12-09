// P04-08 내 자격이 쓰는 POP API 호출과 응답 모양 (04 5.8절, 9.2절 `/api/v1/pop/wd/welders/…`). 읽기만 한다.
import { PopApiError, popGet } from "../api";

export type QualState = "유효" | "만료임박" | "만료" | "취소" | "자격없음";

export interface CardProcess {
  process: string;
  state: QualState;
  last_used_date: string | null;
  expire_date: string | null;
  days_left: number | null;
  gov_wpq_no: string | null;
  retest_plan_date: string | null;
}
export interface CardRange {
  wpq_no: string;
  process: string;
  test_date: string;
  thk_max_mm: string | null;
  od_min_mm: string | null;
  positions: string;
  f_nos: string;
  backing: string | null;
}
export interface CardRecent { used_date: string; process: string; src_kind: string; pass_count: number; joint_nos: string[]; wo_nos: string[] }
export interface WelderCard {
  worker: { worker_seq: number; worker_name: string; emp_no: string; stamp_no: string; affiliation: string | null; is_external: boolean; status: string };
  processes: CardProcess[];
  ranges: CardRange[];
  recent: CardRecent[];
  /** 반장이면 자기 작업반 명단의 용접사를 고를 수 있다 */
  can_pick: boolean;
}
export interface PickWelder { worker_seq: number; stamp_no: string; worker_name: string; emp_no: string }

export const getCard = (workerSeq: number) => popGet<WelderCard>(`/wd/welders/${workerSeq}/card`);
export const getPickList = () => popGet<{ rows: PickWelder[]; can_pick: boolean }>("/wd/welders");
export const errMsg = (e: unknown, fallback = "자격을 받지 못했습니다.") => (e instanceof PopApiError ? e.message : fallback);
