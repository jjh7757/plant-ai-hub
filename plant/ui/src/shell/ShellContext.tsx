import { createContext, useContext, type ComponentType } from "react";
import type { Json, JumpResponse, MenuNode, ProcMenu, ScreenAuth, ScreenDef } from "../api/types";

export interface OpenRequest {
  programId: string;
  /** 없으면 메뉴에서 찾는다. 메뉴에도 없으면 열지 않고 알린다. */
  apiPrefix?: string;
  title?: string;
  /** Jump로 열 때 새 문서를 채울 값 */
  init?: JumpResponse["init"];
  /** 액션의 `open`으로 열 때 그 문서를 조회할 키 */
  key?: Json;
  /** Jump ③: 조회조건을 채워 바로 조회 */
  cond?: Json;
  /** 메뉴 노드의 고정 조건 */
  fixedCond?: Json;
}

export interface ShellValue {
  systemName: string;
  menu: MenuNode[];
  procMenus: ProcMenu[];
  openScreen: (req: OpenRequest) => void;
  /** 프로세스 메뉴 그림을 탭으로 연다 */
  openProc: (id: string) => void;
  setTitle: (docId: string, title: string) => void;
  setDirty: (docId: string, dirty: boolean) => void;
}

export const ShellCtx = createContext<ShellValue | null>(null);

export function useShell(): ShellValue {
  const v = useContext(ShellCtx);
  if (!v) throw new Error("AppShell 안에서만 쓸 수 있습니다.");
  return v;
}

// ---- 틀로 그릴 수 없는 화면(kind: "custom")의 컴포넌트 등록 ----
export interface CustomScreenProps {
  def: ScreenDef; auth: ScreenAuth; apiPrefix: string; docId: string;
  /** Jump·메뉴 고정 조건·액션의 `open`으로 열렸을 때 받은 조회조건과 키(있을 때만). 틀이 그리는 화면이 받는 것과 같다. custom 화면이 첫 조회에 쓴다 */
  openCond?: Json; openKey?: Json;
  fixedCond?: Json;
}
const registry = new Map<string, ComponentType<CustomScreenProps>>();

export function registerScreen(name: string, component: ComponentType<CustomScreenProps>): void {
  registry.set(name, component);
}
export const getRegisteredScreen = (name: string | null | undefined) => (name ? registry.get(name) : undefined);
