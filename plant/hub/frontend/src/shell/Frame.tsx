// 머리 줄(시스템 이름과 이동 경로, 종, 이름, 로그아웃) + 왼쪽 메뉴(그룹별, 서버가 정함) + 본문 자리.
import { useAuth } from "@plant/ui";
import type { ReactNode } from "react";
import { Link, NavLink, Navigate, Outlet, useLocation, useNavigate } from "react-router";
import { SYSTEM_NAME } from "../api";
import { activeKey, allowed, loginUrl } from "../lib/menu";
import { MeProvider, useMe } from "./MeContext";

export function RequireAuth() {
  const { status } = useAuth();
  const { pathname, search } = useLocation();
  if (status === "loading") return <div className="p-6 text-ink-2">불러오는 중...</div>;
  if (status !== "ready") return <Navigate to={loginUrl(pathname + search)} replace />;
  return (
    <MeProvider>
      <Frame />
    </MeProvider>
  );
}

function Frame() {
  const { me, error } = useMe();
  const { pathname } = useLocation();
  if (!me) return <div className="p-6 text-ink-2">{error || "불러오는 중..."}</div>;
  // 메뉴에 없는 화면(권한 밖)을 주소로 열면 첫 화면으로 보낸다. API도 403이다(서버가 정본)
  if (pathname === "/" || !allowed(me.menu, pathname)) return <Navigate to={me.home} replace />;
  const on = me.menu.find((m) => m.key === activeKey(me.menu, pathname));
  const tail = on ? decodeURIComponent(pathname.slice(on.path.length + 1)) : "";
  return (
    <div className="flex h-full flex-col">
      <Header>
        {on && (tail ? <><Sep /><Link to={on.path} className="hover:underline">{on.label}</Link><Sep /><span className="truncate text-ink-2">{tail}</span></> : <><Sep /><span className="text-ink-2">{on.label}</span></>)}
      </Header>
      <div className="flex min-h-0 flex-1">
        <nav className="w-[184px] shrink-0 overflow-y-auto border-r border-line-soft bg-panel p-2" aria-label="메뉴">
          {me.menu.map((m) => (
            <NavLink key={m.key} to={m.path}
              className={`mb-0.5 flex h-8 items-center justify-between rounded-[6px] px-2 ${on?.key === m.key ? "bg-accent-soft text-white" : "text-ink-2 hover:bg-accent-soft hover:text-ink"}`}>
              <span>{m.label}</span>
              {m.key === "notices" && me.unread_notices > 0 && <span className="text-[12px] tabular-nums">{me.unread_notices}</span>}
            </NavLink>
          ))}
        </nav>
        <main className="min-w-0 flex-1 overflow-auto px-6 pt-5 pb-10">
          <Outlet />
        </main>
      </div>
    </div>
  );
}

const Sep = () => <span className="px-2 text-ink-2" aria-hidden="true">/</span>;

function Header({ children }: { children: ReactNode }) {
  const { user, logout } = useAuth();
  const { me } = useMe();
  const navigate = useNavigate();
  return (
    <header className="flex h-10 shrink-0 items-center whitespace-nowrap border-b border-line-soft bg-panel px-4">
      <Link to="/" className="font-medium">{SYSTEM_NAME}</Link>
      {children}
      <div className="flex-1" />
      <Link to="/notices" className="relative mr-4 flex h-8 items-center px-1 text-ink-2 hover:text-ink"
        aria-label={`알림함${me?.unread_notices ? `, 안 읽은 알림 ${me.unread_notices}건` : ""}`} title="알림함">
        <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
          <path d="M8 1.5a4 4 0 0 0-4 4v2.7L2.5 11v1h11v-1L12 8.2V5.5a4 4 0 0 0-4-4zM6.5 13.2a1.5 1.5 0 0 0 3 0z" fill="currentColor" />
        </svg>
        {!!me?.unread_notices && <span className="absolute top-1.5 right-0 h-2 w-2 rounded-full bg-[#F2495C]" />}
      </Link>
      <span title={me?.groups.join(", ")}>{user?.name ?? ""}{user?.emp_no ? ` (${user.emp_no})` : ""}</span>
      <button className="ml-4 cursor-pointer text-ink-2 hover:text-ink" onClick={() => void logout().then(() => navigate("/login", { replace: true }))}>로그아웃</button>
    </header>
  );
}
