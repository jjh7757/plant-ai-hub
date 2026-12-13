// 머리 띠(시스템 이름, 종, 이름·그룹, 로그아웃) + 왼쪽 메뉴(그룹별, 서버가 정함) + 본문 자리.
import { useAuth } from "@plant/ui";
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
  const on = activeKey(me.menu, pathname); // 모니터링(H14)만 어두운 테마(grafana-theme.css)로 그린다
  return (
    <div className={`flex h-full flex-col ${on === "monitor" ? "gf" : ""}`}>
      <Header />
      <div className="flex min-h-0 flex-1">
        <nav className="w-[168px] shrink-0 overflow-y-auto border-r border-line bg-panel py-1" aria-label="메뉴">
          {me.menu.map((m) => (
            <NavLink key={m.key} to={m.path}
              className={`flex items-center justify-between px-3 py-1.5 ${on === m.key ? "bg-accent-soft font-semibold text-accent-dark" : "hover:bg-head"}`}>
              <span>{m.label}</span>
              {m.key === "notices" && me.unread_notices > 0 && <span className="badge badge-bad">{me.unread_notices}</span>}
              {m.screen_id && m.key !== "notices" && <span className="text-[11px] text-ink-2">{m.screen_id}</span>}
            </NavLink>
          ))}
        </nav>
        <main className="min-w-0 flex-1 overflow-auto p-3">
          <Outlet />
        </main>
      </div>
    </div>
  );
}

function Header() {
  const { user, logout } = useAuth();
  const { me } = useMe();
  const navigate = useNavigate();
  const groups = me?.groups.join("·") ?? "";
  return (
    <header className="flex h-[38px] shrink-0 items-stretch bg-accent text-white">
      <Link to="/" className="flex shrink-0 items-center px-3 font-semibold">{SYSTEM_NAME}</Link>
      <div className="flex-1" />
      <Link to="/notices" className="relative flex shrink-0 items-center px-3 hover:bg-white/10"
        aria-label={`알림함${me?.unread_notices ? `, 안 읽은 알림 ${me.unread_notices}건` : ""}`} title="알림함">
        <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
          <path d="M8 1.5a4 4 0 0 0-4 4v2.7L2.5 11v1h11v-1L12 8.2V5.5a4 4 0 0 0-4-4zM6.5 13.2a1.5 1.5 0 0 0 3 0z" fill="currentColor" />
        </svg>
        {!!me?.unread_notices && <span className="absolute right-1 top-1 min-w-[14px] rounded-full bg-danger px-1 text-center text-[10px] leading-[14px]">{me.unread_notices > 99 ? "99+" : me.unread_notices}</span>}
      </Link>
      <div className="flex shrink-0 items-center gap-2 px-3">
        <span>{user?.name ?? ""}{user?.emp_no ? ` (${user.emp_no})` : ""}</span>
        {groups && <span className="text-[11px] opacity-80">{groups}</span>}
      </div>
      <button className="px-3 hover:bg-white/10" onClick={() => void logout().then(() => navigate("/login", { replace: true }))}>로그아웃</button>
    </header>
  );
}
