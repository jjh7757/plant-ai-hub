// 상단 탭 `설정`: 왼쪽에 sy/menu가 준 묶음과 화면, 본문은 공용 화면 틀(ScreenView)이 그린다(개요 3절 "관리 화면").
// ScreenView는 앱 껍데기의 ShellCtx를 읽으므로 그룹웨어 껍데기가 같은 값을 준다.
import { ScreenView, ShellCtx, useDialogs, type MenuNode, type OpenRequest, type ShellValue } from "@plant/ui";
import { useCallback, useMemo, useRef, useState } from "react";
import { NavLink, Navigate, Outlet, useLocation, useNavigate, useOutletContext, useParams } from "react-router";
import { APPROVAL_SETTING_IDS, leavesOf } from "../api";
import { useGwData } from "./GwData";
import { readOpenState, screenPath } from "./openState";
import { navItemClass, SideLayout } from "./SideLayout";

type Pending = { programId: string; init?: OpenRequest["init"]; key?: OpenRequest["key"]; cond?: OpenRequest["cond"]; nonce: number };

/** 메뉴 노드 하나가 보일 화면인가: 읽을 수 있고 전자결재 환경설정 쪽이 아니어야 한다 */
const visible = (n: MenuNode) => !!n.program_id && n.can_read !== false && !APPROVAL_SETTING_IDS.includes(n.program_id);

export function SettingsLayout() {
  const { menu, procMenus, menuLoaded, menuErr } = useGwData();
  const { notify, confirm } = useDialogs();
  const navigate = useNavigate();
  const dirty = useRef(false);
  const [pending, setPending] = useState<Pending | null>(null);

  const leaves = useMemo(() => leavesOf(menu).filter(visible), [menu]);
  const groups = useMemo(() => menu
    .map((g) => ({ ...g, leaves: leavesOf(g.children ?? (g.program_id ? [g] : [])).filter(visible) }))
    .filter((g) => g.leaves.length), [menu]);

  /** 저장하지 않은 변경이 있으면 묻고, 떠났으면 true */
  const go = useCallback(async (to: string, state?: unknown): Promise<boolean> => {
    if (dirty.current && !(await confirm("저장하지 않은 변경이 있습니다. 이 화면을 떠날까요?", { ok: "떠나기", danger: true }))) return false;
    dirty.current = false;
    setPending(null);
    navigate(to, state ? { state } : undefined);
    return true;
  }, [confirm, navigate]);

  const shell = useMemo<ShellValue>(() => ({
    systemName: "설정", menu, procMenus,
    // 화면의 Jump·액션이 다른 관리 화면을 열 때. 설정 탭 안의 화면만 연다.
    openScreen: (req) => {
      // 02-01·02-02는 전자결재 `환경설정`의 화면이다(개요 2.1절). 권한이 있을 때만 그쪽으로 넘긴다.
      if (APPROVAL_SETTING_IDS.includes(req.programId)) {
        if (!leavesOf(menu).some((n) => n.program_id === req.programId && n.can_read !== false)) { notify("없는 화면이거나 볼 권한이 없습니다.", "error"); return; }
        void go(screenPath(req.programId), { open: { programId: req.programId, init: req.init, key: req.key, cond: req.cond, nonce: Date.now() } });
        return;
      }
      const leaf = leaves.find((n) => n.program_id === req.programId);
      if (!leaf) { notify("없는 화면입니다.", "error"); return; }
      void go(`/settings/${encodeURIComponent(req.programId)}`).then((ok) => { if (ok) setPending({ programId: req.programId, init: req.init, key: req.key, cond: req.cond, nonce: Date.now() }); });
    },
    // 그룹웨어는 프로세스 메뉴 그림을 쓰지 않는다(설계서에 없다).
    openProc: () => notify("프로세스 메뉴는 쓰지 않습니다.", "error"),
    setTitle: () => {},
    setDirty: (_id, d) => { dirty.current = d; },
  }), [menu, procMenus, leaves, notify, go]);

  const nav = (
    <>
      {menuErr && <div className="p-2 text-danger">{menuErr}</div>}
      {menuLoaded && !menuErr && groups.length === 0 && <div className="p-2 text-ink-2">열 수 있는 화면이 없습니다.</div>}
      {groups.map((g) => (
        <div key={g.id}>
          <div className="bg-head px-2 py-[3px] font-semibold">{g.name}</div>
          {g.leaves.map((n) => (
            <NavLink key={n.id} to={`/settings/${encodeURIComponent(n.program_id!)}`} title={n.program_id}
              className={({ isActive }) => navItemClass(isActive)} style={{ paddingLeft: 16, opacity: n.implemented === false ? 0.5 : 1 }}
              onClick={(e) => {
                e.preventDefault();
                if (n.implemented === false) { notify("준비 중인 화면입니다.", "error"); return; }
                void go(`/settings/${encodeURIComponent(n.program_id!)}`);
              }}>
              <span className="truncate">{n.name}</span>
            </NavLink>
          ))}
        </div>
      ))}
    </>
  );

  return (
    <ShellCtx.Provider value={shell}>
      <SideLayout title="설정" nav={nav}><Outlet context={{ leaves, pending }} /></SideLayout>
    </ShellCtx.Provider>
  );
}

/** `/settings` 로 들어오면 첫 화면으로 보낸다. 메뉴를 받기 전에는 기다린다. */
export function SettingsIndex() {
  const { menu, menuLoaded } = useGwData();
  const first = leavesOf(menu).find((n) => visible(n) && n.implemented !== false);
  if (!menuLoaded) return <div className="p-6 text-ink-2">불러오는 중...</div>;
  if (!first) return <div className="p-6 text-ink-2">열 수 있는 화면이 없습니다.</div>;
  return <Navigate to={`/settings/${encodeURIComponent(first.program_id!)}`} replace />;
}

export function SettingsScreen() {
  const { programId = "" } = useParams();
  const { menu, menuLoaded } = useGwData();
  const ctxPending = useSettingsPending();
  const { state } = useLocation();
  const leaf = leavesOf(menu).find((n) => n.program_id === programId && visible(n));
  if (!menuLoaded) return <div className="p-6 text-ink-2">불러오는 중...</div>;
  if (!leaf) return <div className="p-6 text-danger" role="alert">없는 화면이거나 볼 권한이 없습니다.</div>;
  if (leaf.implemented === false) return <div className="p-6 text-ink-2" role="status">준비 중인 화면입니다.</div>;
  if (!leaf.api_prefix) return <div className="p-6 text-danger" role="alert">화면 API 주소가 없습니다: {programId}</div>;
  // 전자결재 화면에서 Jump로 넘어온 값은 history state에 실려 온다
  const p = ctxPending && ctxPending.programId === programId ? ctxPending : readOpenState(state, programId);
  return (
    <ScreenView key={`${programId}:${p?.nonce ?? 0}`} docId={programId} programId={programId} apiPrefix={leaf.api_prefix}
      init={p?.init} openKey={p?.key} openCond={p?.cond} fixedCond={leaf.cond} />
  );
}

function useSettingsPending(): Pending | null {
  return useOutletContext<{ pending: Pending | null }>().pending;
}
