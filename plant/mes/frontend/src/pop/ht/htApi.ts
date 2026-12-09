// P04-07 PWHT 패널이 쓰는 POP API 호출과 응답 모양 (04 5.7절, 9.2절 `/api/v1/pop/ht/…`).
import { PopApiError, popGet, popPost, popQs } from "../api";

export interface HtGauge { gauge_no: string | null; valid: boolean | null; due_date: string | null; message: string }
export interface HtItem {
  ci_seq: number; line_no: number; wo_seq: number; erp_wo_no: string | null; item_name: string | null; joint_no: string | null; position: string;
  loaded_at: string | null; loaded_by_nm: string | null; load_temp_c: number | null; load_over: boolean;
  unloaded_at: string | null; unloaded_by_nm: string | null; unload_temp_c: number | null; unload_over: boolean;
}
export interface HtCharge {
  charge_seq: number; charge_no: string; status_name: string; ht_kind_name: string; furnace: HtGauge; recorder: HtGauge;
  tc_actual: number; tgt_temp_min_c: number; tgt_temp_max_c: number; tgt_hold_min: number; tgt_rate_from_c: number | null;
  tgt_heat_rate_max: number | null; tgt_cool_rate_max: number | null; tgt_load_max_c: number | null; items: HtItem[];
}
export interface HtState {
  can_save: boolean; can_proc_done: boolean; block_codes: string[]; messages: string[]; proc_done_message?: string | null;
  progress: { done: number; total: number; label: string }; charge: HtCharge | null;
  charges: { charge_seq: number; charge_no: string; status_name: string; ht_kind_name: string }[]; gauges_ok: boolean | null;
}

export const getPanel = (wo: number, charge?: number, poll = false) => popGet<HtState>(`/ht/panel${popQs({ wo, charge })}`, { poll });
export const postLoad = (c: number, ci: number, b: { position: string; load_temp_c: string }) =>
  popPost<{ message: string }>(`/ht/charges/${c}/items/${ci}/load`, b);
export const postHeat = (c: number, wo?: number) => popPost<{ message: string }>(`/ht/charges/${c}/heat-start`, { wo_seq: wo });
export const postUnload = (c: number, ci: number, b: { unload_temp_c: string }) => popPost<{ message: string }>(`/ht/charges/${c}/items/${ci}/unload`, b);
export const postAttach = (c: number, files: { name: string; data_b64: string }[]) => popPost<{ message: string }>(`/ht/charges/${c}/attach`, { files });
export const errMsg = (e: unknown, fallback = "처리하지 못했습니다.") => (e instanceof PopApiError ? e.message : fallback);
