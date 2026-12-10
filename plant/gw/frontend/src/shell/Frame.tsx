// 머리 띠(시스템 이름, 상단 탭 넷, 종, 이름 메뉴)와 본문 자리. 개요 2.1절·3절.
import { ScreenLock, useAuth } from "@plant/ui";
import { useEffect, useRef, useState } from "react";
import { Link, NavLink, Navigate, Outlet, useLocation, useNavigate } from "react-router";
import { SYSTEM_NAME } from "../api";
import { GwDataProvider, useGwData } from "./GwData";
import { loginUrl } from "./nextPath";
import { AbsenceBadgeSlot } from "./slots";

/** 로그인하지 않았으면 로그인 화면으로 보낸다. 돌아올 주소는 경로만 싣는다(개요 9.3절). */
export function RequireAuth() {
  const { status } = useAuth();
  const { pathname, search } = useLocation();
  if (status === "loading") return <div className="p-6 text-ink-2">불러오는 중...</div>;
  if (status !== "ready") return <Navigate to={loginUrl(pathname + search)} replace />;
  return (
    <GwDataProvider>
      <Frame />
      <ScreenLock />
    </GwDataProvider>
  );
}

function Frame() {
  return (
    <div className="flex h-full flex-col">
      <Header />
      <Outlet />
    </div>
  );
}

const tabClass = (on: boolean) =>
  `flex h-full shrink-0 items-center px-3 whitespace-nowrap ${on ? "bg-white/20 font-semibold" : "hover:bg-white/10"}`;

function Header() {
  const { hasSettings, unread } = useGwData();
  const { pathname } = useLocation();
  const is = (p: string) => pathname === p || pathname.startsWith(p + "/");
  // /me 와 알림함은 탭 밖의 화면이라 어느 탭도 켜지 않는다.
  return (
    <header className="flex h-[38px] shrink-0 items-stretch bg-accent text-white">
      <Link to="/dashboard" className="flex shrink-0 items-center px-3 font-semibold">{SYSTEM_NAME}</Link>
      <nav className="flex min-w-0 flex-1 items-stretch overflow-x-auto" aria-label="상단 탭">
        <NavLink to="/dashboard" className={tabClass(is("/dashboard"))}>대시보드</NavLink>
        <NavLink to="/org" className={tabClass(is("/org"))}>조직도</NavLink>
        <NavLink to="/approval" className={tabClass(is("/approval"))}>전자결재</NavLink>
        {hasSettings && <NavLink to="/settings" className={tabClass(is("/settings"))}>설정</NavLink>}
      </nav>
      <Link to="/me/inbox" className="relative flex shrink-0 items-center px-3 hover:bg-white/10" aria-label={`알림함${unread ? `, 안 읽은 알림 ${unread}건` : ""}`} title="알림함">
        <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
          <path d="M8 1.5a4 4 0 0 0-4 4v2.7L2.5 11v1h11v-1L12 8.2V5.5a4 4 0 0 0-4-4zM6.5 13.2a1.5 1.5 0 0 0 3 0z" fill="currentColor" />
        </svg>
        {unread > 0 && <span className="absolute right-1 top-1 min-w-[14px] rounded-full bg-danger px-1 text-center text-[10px] leading-[14px]">{unread > 99 ? "99+" : unread}</span>}
      </Link>
      <NameMenu />
    </header>
  );
}

/** 이름 메뉴: 내 정보 · 부재설정 · 로그아웃 (01 5.6절) */
function NameMenu() {
  const { user, logout } = useAuth();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();
  const { pathname } = useLocation();
  useEffect(() => setOpen(false), [pathname]);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    window.addEventListener("mousedown", h);
    window.addEventListener("keydown", k);
    return () => { window.removeEventListener("mousedown", h); window.removeEventListener("keydown", k); };
  }, [open]);

  // 직급 칸 이름은 설계서가 정하지 않았다. 백엔드 약속의 `rank_nm`을 `이름 직급` 꼴로 보인다.
  const rank = typeof user?.rank_nm === "string" ? user.rank_nm : "";
  const label = `${user?.name ?? ""}${rank ? ` ${rank}` : ""}`;
  const item = "block w-full px-3 py-1.5 text-left text-ink hover:bg-head";
  return (
    <div ref={ref} className="relative flex shrink-0 items-stretch">
      <button className="flex items-center gap-1 px-3 hover:bg-white/10" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <span className="max-w-[9em] truncate">{label}</span><AbsenceBadgeSlot /><span aria-hidden="true">▾</span>
      </button>
      {open && (
        <div role="menu" className="absolute right-0 top-full z-50 min-w-[140px] border border-line bg-panel text-ink shadow-md">
          <button role="menuitem" className={item} onClick={() => navigate("/me")}>내 정보</button>
          <button role="menuitem" className={item} onClick={() => navigate("/approval/settings/absence")}>부재설정</button>
          <button role="menuitem" className={item} onClick={() => void logout().then(() => navigate("/login", { replace: true }))}>로그아웃</button>
        </div>
      )}
    </div>
  );
}
