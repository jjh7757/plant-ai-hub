// @plant/ui — 네 시스템이 같이 쓰는 공용 화면 틀.
export { AppShell, type AppShellProps } from "./shell/AppShell";
export { registerScreen, useShell, type CustomScreenProps, type OpenRequest } from "./shell/ShellContext";
export { useDialogs } from "./shell/Dialogs";
export { useAuth } from "./auth/AuthProvider";
export { ScreenView, type ScreenViewProps } from "./screen/ScreenView";
export { api, get, post, ApiError, onUnauthorized } from "./api/client";
export type * from "./api/types";

// ---- PMS 화면 앱이 custom 화면과 상단 띠 부품을 만들 때 쓰는 것(추가만. 2026-12-09) ----
export { Modal } from "./shell/Dialogs";
export { FieldEditor, loadCodes, type FieldEditorProps } from "./screen/FieldEditor";
export { CodeHelpDialog, searchCodeHelp } from "./screen/CodeHelpDialog";
export { qs, download, saveBase64File } from "./api/client";
export { groupRanges, visibleForTab } from "./logic/fields";
export { helpFill, resolveDefaults } from "./logic/save";
export { withFixed } from "./logic/nav";
export { ExcelReasonDialog } from "./screen/ExcelReasonDialog";
export { parseReasonRequired, type ReasonRequired } from "./logic/excel";
