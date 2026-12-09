// POP 틀에 다른 문서(03·04·05·06)의 부품을 끼우는 등록 자리 (03 5.2절).
// 각 문서의 패널 파일이 import 되면서 한 번 등록한다. 틀(PopMain)은 코드를 모른 채 이름으로 찾아 그린다.
import type { ComponentType } from "react";

/** 틀이 패널에 주는 것의 일부. 나머지(wo·result·work_date·now …)는 03이 채울 때 늘린다. */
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
