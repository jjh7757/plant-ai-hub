// 앱 껍데기: 위쪽 띠, 왼쪽 업무 메뉴, 가운데 탭 문서. 시스템마다 이름과 API 주소만 넘겨 쓴다.
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { HashRouter, Navigate, Route, Routes, useLocation, useNavigate } from "react-router";
import { get, setApiBase } from "../api/client";
import type { Json, MenuNode, ProcMenu } from "../api/types";
import { AuthProvider, useAuth } from "../auth/AuthProvider";
import { LoginView, PasswordChangeForm } from "../auth/LoginView";
import { ScreenLock } from "../auth/ScreenLock";
import { ScreenView } from "../screen/ScreenView";
import { DialogsProvider, Modal, useDialogs } from "./Dialogs";
import { condFromSearch, condSig, findLeaf, programIdFromPath, requestFromUrl, searchOfCond, unavailableReason } from "../logic/nav";
import { groupByBundle } from "../logic/proc";
import { ProcView } from "./ProcView";
import { ShellCtx, getRegisteredScreen, type OpenRequest, type ShellValue } from "./ShellContext";

export interface AppShellProps {
  /** 위쪽 띠와 로그인 화면에 보이는 시스템 이름 */
  systemName: string;
  /** API 루트. 기본 `/api/v1` */
  apiBase?: string;
  /** 위쪽 띠에서 시스템 이름과 사용자 이름 사이에 그릴 것(알림 종·검색창 같은 시스템 전용 부품). `useShell()`을 쓸 수 있다. */
  headerExtra?: ReactNode;
  /** 로그인한 뒤 열린 탭이 없을 때 처음 열 화면의 프로그램ID. 메뉴에 없거나 열 수 없으면 열지 않고 넘어간다. */
  homeProgramId?: string;
}

export function AppShell(props: AppShellProps) {
  const [ready, setReady] = useState(false);
  setApiBase(props.apiBase ?? "/api/v1");

  useEffect(() => {
    // 가짜 서버는 개발 서버를 VITE_MOCK=1로 띄웠을 때만 불러온다. 운영 빌드에서는 이 분기가 통째로 빠진다.
    if (import.meta.env.VITE_MOCK === "1") {
      void import("../mock/install").then((m) => { m.installMock(); setReady(true); });
    } else setReady(true);
  }, []);
  useEffect(() => { document.title = props.systemName; }, [props.systemName]);

  if (!ready) return null;
  return (
    <HashRouter>
      <DialogsProvider>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginGate systemName={props.systemName} />} />
            {/* 화면 주소(#/s/프로그램ID)가 바뀌어도 탭 문서가 사라지지 않게 길 하나로 받는다 */}
            <Route path="*" element={<ShellGate {...props} />} />
          </Routes>
        </AuthProvider>
      </DialogsProvider>
    </HashRouter>
  );
}

function Splash() { return <div className="p-6 text-ink-2">불러오는 중...</div>; }

function LoginGate({ systemName }: { systemName: string }) {
  const { status } = useAuth();
  if (status === "loading") return <Splash />;
  if (status === "ready") return <Navigate to="/" replace />;
  return <LoginView systemName={systemName} />;
}

function ShellGate(props: AppShellProps) {
  const { status } = useAuth();
  if (status === "loading") return <Splash />;
  if (status !== "ready") return <Navigate to="/login" replace />;
  return <Shell {...props} />;
}

// ---------------------------------------------------------------------------

interface Doc {
  id: string; /** 프로세스 메뉴 그림이면 그 id */ procId?: string; programId: string; apiPrefix: string; title: string;
  init?: OpenRequest["init"]; key?: Json; cond?: Json; fixedCond?: Json; dirty: boolean;
}

let docSeq = 0;

function Shell({ systemName, headerExtra, homeProgramId }: AppShellProps) {
  const { user, logout } = useAuth();
  const { notify, confirm } = useDialogs();
  const [menu, setMenu] = useState<MenuNode[]>([]);
  const [procMenus, setProcMenus] = useState<ProcMenu[]>([]);
  const [menuErr, setMenuErr] = useState("");
  const [docs, setDocs] = useState<Doc[]>([]);
  const [activeId, setActiveId] = useState("");
  const [pwOpen, setPwOpen] = useState(false);
  const location = useLocation();
  const navigate = useNavigate();
  const urlProgramId = programIdFromPath(location.pathname);

  useEffect(() => {
    get<{ menu: MenuNode[]; proc_menus?: ProcMenu[] }>("sy/menu").then((r) => { setMenu(r.menu); setProcMenus(r.proc_menus ?? []); }).catch((e) => setMenuErr(e instanceof Error ? e.message : "메뉴를 받지 못했습니다."));
  }, []);

  // 최신 docs·menu를 openScreen이 읽을 수 있게 ref로 둔다(콜백 모양을 바꾸지 않으려고).
  const docsRef = useRef(docs); docsRef.current = docs;
  const menuRef = useRef(menu); menuRef.current = menu;

  const openScreen = useCallback((req: OpenRequest) => {
    const leaf = findLeaf(menuRef.current, req.programId, req.fixedCond);
    const reason = leaf ? unavailableReason(leaf) : null;
    if (reason) { notify(reason, "error"); return; }
    const apiPrefix = req.apiPrefix ?? leaf?.api_prefix;
    // 메뉴에도 없고 넘겨받은 주소도 없으면 추측하지 않고 알린다.
    if (!apiPrefix) { notify("없는 화면입니다.", "error"); return; }
    // 같은 화면이라도 고정 조건이 다르면 다른 탭이다. 키·조건이 같은 문서는 그 탭으로 간다.
    const fixed = req.fixedCond ?? leaf?.cond;
    const sig = (key?: Json, cond?: Json, fx?: Json) => JSON.stringify([key ? JSON.stringify(key) : "", cond ? condSig(cond) : null, condSig(fx)]);
    const exist = !req.init && docsRef.current.find((d) => d.programId === req.programId && !d.init && sig(d.key, d.cond, d.fixedCond) === sig(req.key, req.cond, fixed));
    if (exist) { setActiveId(exist.id); return; }
    const id = `d${++docSeq}`;
    setDocs((ds) => [...ds, { id, programId: req.programId, apiPrefix, title: req.title ?? leaf?.name ?? req.programId, init: req.init, key: req.key, cond: req.cond, fixedCond: fixed, dirty: false }]);
    setActiveId(id);
  }, [notify]);

  const openProc = useCallback((id: string) => {
    const pm = procMenusRef.current.find((m) => m.id === id);
    if (!pm) { notify("없는 프로세스 메뉴입니다.", "error"); return; }
    const exist = docsRef.current.find((d) => d.procId === id);
    if (exist) { setActiveId(exist.id); return; }
    const newId = `d${++docSeq}`;
    setDocs((ds) => [...ds, { id: newId, procId: id, programId: "", apiPrefix: "", title: pm.name, dirty: false }]);
    setActiveId(newId);
  }, [notify]);
  const procMenusRef = useRef(procMenus); procMenusRef.current = procMenus;

  // 주소 ↔ 활성 탭. 주소가 바뀌면 그 화면을 열고(이미 열려 있으면 그 탭으로), 탭이 바뀌면 주소를 맞춘다.
  const activeRef = useRef(activeId); activeRef.current = activeId;
  useEffect(() => {
    if (!urlProgramId || !menu.length) return;
    const cur = docsRef.current.find((d) => d.id === activeRef.current);
    const urlCond = condFromSearch(location.search);
    if (cur?.programId === urlProgramId && condSig(cur.fixedCond) === condSig(urlCond)) return; // 탭 전환이 만든 주소 변경
    const req = requestFromUrl(menuRef.current, urlProgramId, location.search);
    if (!req) { notify("없는 화면입니다.", "error"); navigate("/", { replace: true }); return; }
    openScreen(req);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlProgramId, location.search, menu, openScreen, navigate, notify]);
  // 처음 열린 탭이 없으면 홈 화면을 연다(메뉴에 없거나 못 열면 조용히 넘어간다). 주소로 화면을 지정했으면 그쪽이 먼저다.
  const homeDone = useRef(false);
  useEffect(() => {
    if (homeDone.current || !menu.length) return;
    homeDone.current = true;
    if (!homeProgramId || urlProgramId || docsRef.current.length) return;
    const leaf = findLeaf(menuRef.current, homeProgramId);
    if (!leaf || unavailableReason(leaf) || !leaf.api_prefix) return;
    // 틀로 못 그리는 화면(custom)인데 그 컴포넌트가 아직 등록되지 않았으면 오류 탭을 열지 않고 넘어간다.
    get<{ def: { kind: string; component?: string | null } }>(`${leaf.api_prefix}/def`)
      .then((r) => { if (r.def.kind === "custom" && !getRegisteredScreen(r.def.component)) return; openScreen({ programId: homeProgramId }); })
      .catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [menu, homeProgramId, openScreen]);
  useEffect(() => {
    const d = docs.find((x) => x.id === activeId);
    if (!d) return;
    const target = d.procId ? "/" : `/s/${d.programId}${searchOfCond(d.fixedCond)}`;
    if (location.pathname + location.search !== target) navigate(target, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId]);

  const value = useMemo<ShellValue>(() => ({
    systemName, menu, procMenus, openScreen, openProc,
    // 메뉴 항목 이름이 이미 탭 제목이면(같은 화면의 고정 조건별 항목) 화면 정의의 이름으로 덮지 않는다.
    setTitle: (id, title) => setDocs((ds) => ds.map((d) => (d.id === id && d.title === d.programId && d.title !== title ? { ...d, title } : d))),
    setDirty: (id, dirty) => setDocs((ds) => ds.map((d) => (d.id === id && d.dirty !== dirty ? { ...d, dirty } : d))),
  }), [systemName, menu, procMenus, openScreen, openProc]);

  async function closeDoc(d: Doc) {
    if (d.dirty && !(await confirm(`"${d.title}"에 저장하지 않은 변경이 있습니다. 닫을까요?`, { ok: "닫기", danger: true }))) return;
    setDocs((ds) => {
      const i = ds.findIndex((x) => x.id === d.id);
      const rest = ds.filter((x) => x.id !== d.id);
      if (activeId === d.id) setActiveId(rest[Math.min(i, rest.length - 1)]?.id ?? "");
      return rest;
    });
  }

  // 저장하지 않은 문서가 있으면 창을 닫을 때 브라우저가 한 번 더 묻는다.
  useEffect(() => {
    const h = (e: BeforeUnloadEvent) => { if (docs.some((d) => d.dirty)) { e.preventDefault(); } };
    window.addEventListener("beforeunload", h);
    return () => window.removeEventListener("beforeunload", h);
  }, [docs]);

  return (
    <ShellCtx.Provider value={value}>
      <div className="flex h-full flex-col">
        <header className="flex h-[34px] shrink-0 items-center gap-3 bg-accent px-3 text-white">
          <span className="font-semibold">{systemName}</span>
          {headerExtra}
          <span className="flex-1" />
          <span>{user?.name}{user?.dept_nm ? ` (${user.dept_nm})` : ""}</span>
          <button className="btn" style={{ height: 22 }} onClick={() => setPwOpen(true)}>비밀번호 변경</button>
          <button className="btn" style={{ height: 22 }} onClick={() => void logout()}>로그아웃</button>
        </header>
        <div className="flex min-h-0 flex-1">
          <SideMenu menu={menu} procMenus={procMenus} error={menuErr} onOpenProc={openProc} onOpen={(n) => openScreen({ programId: n.program_id!, apiPrefix: n.api_prefix, title: n.name, fixedCond: n.cond })} />
          <main className="flex min-w-0 flex-1 flex-col">
            <div className="tab-strip shrink-0 overflow-x-auto px-1 pt-1" role="tablist">
              {docs.map((d) => (
                <div key={d.id} role="tab" aria-selected={d.id === activeId} className={`tab flex items-center gap-1.5 ${d.id === activeId ? "on" : ""}`}
                  onClick={() => setActiveId(d.id)} onMouseDown={(e) => { if (e.button === 1) { e.preventDefault(); void closeDoc(d); } }}>
                  <span>{d.title}{d.dirty ? " *" : ""}</span>
                  <button className="text-ink-2 hover:text-danger" aria-label={`${d.title} 닫기`} onClick={(e) => { e.stopPropagation(); void closeDoc(d); }}>x</button>
                </div>
              ))}
            </div>
            <div className="min-h-0 flex-1">
              {docs.length === 0 && <div className="p-8 text-ink-2">왼쪽 메뉴에서 화면을 열면 여기에 탭으로 쌓입니다.</div>}
              {docs.map((d) => (
                <div key={d.id} className="h-full" style={{ display: d.id === activeId ? undefined : "none" }}>
                  {d.procId
                    ? <ProcView menu={procMenus.find((m) => m.id === d.procId)!} />
                    : <ScreenView docId={d.id} programId={d.programId} apiPrefix={d.apiPrefix} init={d.init} openKey={d.key} openCond={d.cond} fixedCond={d.fixedCond} />}
                </div>
              ))}
            </div>
          </main>
        </div>
      </div>
      {pwOpen && (
        <Modal title="비밀번호 변경" onClose={() => setPwOpen(false)} width={380}>
          <PasswordChangeForm onDone={() => { setPwOpen(false); notify("비밀번호를 바꿨습니다."); }} onCancel={() => setPwOpen(false)} />
        </Modal>
      )}
      <ScreenLock />
    </ShellCtx.Provider>
  );
}

// ---------------------------------------------------------------------------

function LockIcon() {
  return (
    <svg width="11" height="11" viewBox="0 0 12 12" aria-label="권한 없음" role="img" className="shrink-0">
      <rect x="2" y="5.5" width="8" height="5.5" fill="currentColor" />
      <path d="M3.8 5.5V4a2.2 2.2 0 0 1 4.4 0v1.5" fill="none" stroke="currentColor" strokeWidth="1.2" />
    </svg>
  );
}

function SideMenu({ menu, procMenus, error, onOpen, onOpenProc }: { menu: MenuNode[]; procMenus: ProcMenu[]; error: string; onOpen: (n: MenuNode) => void; onOpenProc: (id: string) => void }) {
  const { notify } = useDialogs();
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [q, setQ] = useState("");
  const [mode, setMode] = useState<"biz" | "proc">("biz");
  const toggle = (id: string, cur: boolean) => setOpen((o) => ({ ...o, [id]: !cur }));
  const needle = q.trim();

  // 검색어가 있으면 이름이 맞는 화면만 남기고 상위를 펼친다.
  const filtered = useMemo(() => {
    if (!needle) return menu;
    const walk = (n: MenuNode): MenuNode | null => {
      if (n.program_id) return n.name.includes(needle) || n.program_id.toLowerCase().includes(needle.toLowerCase()) ? n : null;
      const kids = (n.children ?? []).map(walk).filter((x): x is MenuNode => !!x);
      return kids.length ? { ...n, children: kids } : null;
    };
    return menu.map(walk).filter((x): x is MenuNode => !!x);
  }, [menu, needle]);

  const node = (n: MenuNode, depth: number) => {
    if (n.program_id) {
      const reason = unavailableReason(n);
      const locked = n.can_read === false;
      return (
        <button key={n.id} className={`flex w-full items-center gap-1.5 py-[3px] text-left hover:bg-head ${reason ? "text-ink-2" : ""}`}
          style={{ paddingLeft: 8 + depth * 12, opacity: n.implemented === false ? 0.5 : 1 }} title={reason ?? n.program_id}
          onClick={() => { if (reason) notify(reason, "error"); else onOpen(n); }}>
          {locked && <LockIcon />}<span className="truncate">{n.name}</span>
        </button>
      );
    }
    const isOpen = needle ? true : (open[n.id] ?? depth === 0);
    return (
      <div key={n.id}>
        <button className={`flex w-full items-center gap-1 py-[3px] text-left hover:bg-head ${depth === 0 ? "font-semibold" : ""}`}
          style={{ paddingLeft: 4 + depth * 12 }} aria-expanded={isOpen} onClick={() => toggle(n.id, isOpen)}>
          <span className="w-3 text-ink-2">{isOpen ? "▾" : "▸"}</span><span className="truncate">{n.name}</span>
        </button>
        {isOpen && n.children?.map((c) => node(c, depth + 1))}
      </div>
    );
  };

  return (
    <nav className="flex w-[220px] shrink-0 flex-col border-r border-line bg-panel" aria-label="업무 메뉴">
      <div className="flex shrink-0 border-b border-line text-center" role="tablist" aria-label="메뉴 종류">
        {([["biz", "업무 메뉴"], ["proc", "프로세스 메뉴"]] as const).map(([m, l]) => (
          <button key={m} role="tab" aria-selected={mode === m} onClick={() => setMode(m)}
            className={`flex-1 py-1 ${mode === m ? "border-b-2 border-accent font-semibold text-accent" : "text-ink-2"}`}>{l}</button>
        ))}
      </div>
      {mode === "biz" && <div className="p-1.5"><input className="inp" placeholder="화면 찾기" value={q} onChange={(e) => setQ(e.target.value)} aria-label="화면 찾기" /></div>}
      <div className="min-h-0 flex-1 overflow-auto pb-2">
        {error && <div className="p-2 text-danger">{error}</div>}
        {mode === "biz" && filtered.map((n) => node(n, 0))}
        {mode === "biz" && !error && menu.length === 0 && <div className="p-2 text-ink-2">메뉴가 없습니다.</div>}
        {mode === "proc" && groupByBundle(procMenus).map((g) => (
          <div key={g.bundle}>
            <div className="bg-head px-2 py-[3px] font-semibold">{g.bundle}</div>
            {g.menus.map((m) => (
              <button key={m.id} className="flex w-full items-center py-[3px] pl-4 text-left hover:bg-head" onClick={() => onOpenProc(m.id)}><span className="truncate">{m.name}</span></button>
            ))}
          </div>
        ))}
        {mode === "proc" && procMenus.length === 0 && <div className="p-2 text-ink-2">프로세스 메뉴가 없습니다.</div>}
      </div>
    </nav>
  );
}
