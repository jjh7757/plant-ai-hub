// 전자결재 `환경설정`의 관리 화면(02-01 양식관리, 02-02 직인관리)을 공용 화면 틀로 그린다.
// 공용 틀은 앱 껍데기의 ShellCtx를 읽으므로 여기서 같은 값을 준다. Jump·액션의 `open`은 화면 ID에 따라
// 전자결재 환경설정 또는 `설정` 탭의 화면으로 넘긴다.
import { ScreenView, ShellCtx, useDialogs, type OpenRequest, type ShellValue } from "@plant/ui";
import { useMemo, useRef } from "react";
import { useLocation, useNavigate } from "react-router";
import { leavesOf } from "../api";
import { useGwData } from "./GwData";
import { readOpenState, screenPath, type OpenState } from "./openState";

export function ApprovalScreen({ programId, init, nonce = 0 }: { programId: string; init?: OpenRequest["init"]; nonce?: number }) {
  const { menu, procMenus, menuLoaded } = useGwData();
  const { notify, confirm } = useDialogs();
  const navigate = useNavigate();
  const { state } = useLocation();
  const dirty = useRef(false);
  const leaf = leavesOf(menu).find((n) => n.program_id === programId && n.can_read !== false);

  const shell = useMemo<ShellValue>(() => ({
    systemName: "전자결재", menu, procMenus,
    openScreen: (req) => {
      if (!leavesOf(menu).some((n) => n.program_id === req.programId && n.can_read !== false)) { notify("없는 화면이거나 볼 권한이 없습니다.", "error"); return; }
      void (async () => {
        if (dirty.current && !(await confirm("저장하지 않은 변경이 있습니다. 이 화면을 떠날까요?", { ok: "떠나기", danger: true }))) return;
        dirty.current = false;
        const open: OpenState = { programId: req.programId, init: req.init, key: req.key, cond: req.cond, nonce: Date.now() };
        navigate(screenPath(req.programId), { state: { open } });
      })();
    },
    openProc: () => notify("프로세스 메뉴는 쓰지 않습니다.", "error"),
    setTitle: () => {},
    setDirty: (_id, d) => { dirty.current = d; },
  }), [menu, procMenus, notify, confirm, navigate]);

  if (!menuLoaded) return <div className="p-6 text-ink-2">불러오는 중...</div>;
  if (!leaf) return <div className="p-6 text-danger" role="alert">없는 화면이거나 볼 권한이 없습니다.</div>;
  if (!leaf.api_prefix) return <div className="p-6 text-danger" role="alert">화면 API 주소가 없습니다: {programId}</div>;
  const open = readOpenState(state, programId);
  return (
    <ShellCtx.Provider value={shell}>
      <ScreenView key={`${programId}:${open?.nonce ?? 0}:${nonce}`} docId={programId} programId={programId} apiPrefix={leaf.api_prefix}
        init={init ?? open?.init} openKey={open?.key} openCond={open?.cond} fixedCond={leaf.cond} />
    </ShellCtx.Provider>
  );
}
