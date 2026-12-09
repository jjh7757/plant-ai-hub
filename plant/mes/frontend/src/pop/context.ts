import { createContext, useContext } from "react";
import type { PopTerminal, PopWorker } from "./api";

export interface PopContextValue {
  terminal: PopTerminal;
  worker: PopWorker;
  /** 머리 띠·알림 수 등을 서버에서 다시 읽는다 */
  refresh: () => Promise<void>;
  /** 등록된 창(registerPopDialog)을 연다. 없으면 "준비 중" 창 */
  openDialog: (dialogId: string, ctx?: Record<string, unknown>) => void;
  closeDialog: () => void;
  logout: (reason?: string) => Promise<void>;
  openPinChange: () => void;
}

export const PopContext = createContext<PopContextValue | null>(null);

export function usePop(): PopContextValue {
  const v = useContext(PopContext);
  if (!v) throw new Error("POP 틀 안에서만 쓸 수 있습니다.");
  return v;
}
