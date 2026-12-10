// @plant/ui — 네 시스템이 같이 쓰는 공용 화면 틀.
export { AppShell, type AppShellProps } from "./shell/AppShell";
export { registerScreen, useShell, type CustomScreenProps, type OpenRequest } from "./shell/ShellContext";
export { useDialogs } from "./shell/Dialogs";
export { useAuth } from "./auth/AuthProvider";
export { ScreenView, type ScreenViewProps } from "./screen/ScreenView";
export { api, get, post, ApiError, onUnauthorized } from "./api/client";
export type * from "./api/types";
// 그룹웨어(plant/gw)가 자기 껍데기를 만들려고 더한 내보내기 (2026-12-09). 있는 동작은 바꾸지 않았다.
export { AuthProvider } from "./auth/AuthProvider";
export { ScreenLock } from "./auth/ScreenLock";
export { DialogsProvider, Modal } from "./shell/Dialogs";
export { ShellCtx, type ShellValue } from "./shell/ShellContext";
export { setApiBase, setCsrfToken } from "./api/client";
