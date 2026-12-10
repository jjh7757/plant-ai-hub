// POP 틀에 다른 문서(03·04·05·06)의 부품을 끼우는 등록 자리 (03 5.2절).
// 각 문서의 패널 파일이 import 되면서 한 번 등록한다. 틀(PopMain)은 코드를 모른 채 이름으로 찾아 그린다.
import type { ComponentType } from "react";

/**
 * 틀이 패널에 주는 것(03 5.2절). 기본 키 넷 말고 틀이 채우는 키: `wo`(02 wo_get 결과의 화면용 모양: wo_seq·erp_wo_no·proc_cd·status_name·
 * wo_qty·start_ok …), `result`(열린 실적 카드 또는 null: result_seq·result_no·start_at·workers[]·paused), `work_date`, `shift_kind`, `now`.
 */
export interface PopPanelCtx {
  plant_seq: number;
  crew_seq: number;
  term_seq: number;
  worker_seq: number;
  [key: string]: unknown;
}

export interface PopPanelProps {
  ctx: PopPanelCtx;
  /** 패널이 화면 이벤트 `panel:changed`를 내는 길 (틀이 state를 다시 부른다) */
  onChanged?: () => void;
  /** 고른 작업지시 (`ctx.wo`와 같은 값). 고르지 않았으면 틀이 패널을 그리지 않는다 */
  wo?: Record<string, unknown> & { wo_seq: number; erp_wo_no: string };
  /** 내가 든 열린 실적 카드 또는 null (`ctx.result`와 같은 값) */
  result?: (Record<string, unknown> & { result_seq: number; result_no: string; start_at: string; paused: boolean }) | null;
  /** 이 패널의 `state(ctx)` — can_save·can_proc_done·block_codes·messages·progress·pending_input·selection(+ 틀이 막았으면 frame_block) */
  state?: Record<string, unknown> | null;
  /** 틀의 `GET main`을 다시 읽는다(`onChanged`와 같다) */
  reload?: () => void;
}

export interface PopTabDef { label: string; component: ComponentType<PopPanelProps>; order?: number }
export interface PopDialogProps { ctx?: Record<string, unknown>; onClose: () => void }

const panels = new Map<string, ComponentType<PopPanelProps>>();
const tabs = new Map<string, PopTabDef>();
const dialogs = new Map<string, ComponentType<PopDialogProps>>();

/** ⑥ 작업조건·⑦ 품질검사 패널. 이름 = 패널코드(WD_WELD, HT_PWHT, QI_POINT, QI_NDE, QI_HYDRO, PP_CUT …) */
export const registerPopPanel = (panelCd: string, component: ComponentType<PopPanelProps>) => { panels.set(panelCd, component); };
/** 아래 탭. 탭 id는 설계서 화면 ID(P03-06 실적등록, P03-07 자재투입, P03-08 작업이력) */
export const registerPopTab = (tabId: string, def: PopTabDef) => { tabs.set(tabId, def); };
/** 창(P03-02 생산품목 선택, P03-05 관리자호출, P03-09 자재 수령·식별표, P06-01 LOT-추적 …). 이름 = 화면 ID */
export const registerPopDialog = (dialogId: string, component: ComponentType<PopDialogProps>) => { dialogs.set(dialogId, component); };

export const getPopPanel = (panelCd: string | null | undefined) => (panelCd ? panels.get(panelCd) : undefined);
export const getPopTab = (tabId: string) => tabs.get(tabId);
export const getPopDialog = (dialogId: string) => dialogs.get(dialogId);
