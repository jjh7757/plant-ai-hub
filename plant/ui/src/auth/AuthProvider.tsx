import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { get, onUnauthorized, post, setCsrfToken } from "../api/client";
import type { UserInfo } from "../api/types";
import { syncServerToday } from "../logic/serverClock";

export type AuthStatus = "loading" | "anon" | "mfa" | "password" | "ready";

interface AuthValue {
  status: AuthStatus;
  /** 2단계 인증번호를 보낸 주소(가린 모양) */
  sentTo: string;
  user: UserInfo | null;
  /** 화면잠금 기준시간(분). 없으면 잠그지 않는다. */
  lockMinutes: number | null;
  locked: boolean;
  setLocked: (v: boolean) => void;
  login: (userId: string, password: string) => Promise<void>;
  verifyMfa: (code: string) => Promise<void>;
  changePassword: (current: string, next: string) => Promise<void>;
  logout: () => Promise<void>;
  /** 잠긴 화면을 풀기 위해 비밀번호를 다시 확인한다. */
  unlock: (password: string) => Promise<void>;
}

const Ctx = createContext<AuthValue | null>(null);

// 규격 2.0절의 모양 하나만 받는다.
interface LoginResp { next: "done" | "mfa" | "password"; csrf_token?: string; user?: UserInfo; sent_to?: string }
interface MeResp { user: UserInfo; csrf_token?: string; screen_lock_minutes?: number; must_change_password?: boolean }

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [user, setUser] = useState<UserInfo | null>(null);
  const [lockMinutes, setLockMinutes] = useState<number | null>(null);
  const [locked, setLocked] = useState(false);
  const [sentTo, setSentTo] = useState("");

  const applyMe = useCallback((me: MeResp) => {
    setUser(me.user);
    syncServerToday(me.user?.today); // 화면의 "오늘"·"지금"이 서버 날짜를 따르게 한다
    setCsrfToken(me.csrf_token);
    const min = me.screen_lock_minutes;
    setLockMinutes(typeof min === "number" && min > 0 ? min : null);
    setLocked(false);
    // 비밀번호를 바꿔야 하는 사용자는 변경 화면만 연다.
    setStatus(me.must_change_password ? "password" : "ready");
  }, []);

  const refresh = useCallback(async () => {
    try { applyMe(await get<MeResp>("auth/me")); } catch { setStatus("anon"); setUser(null); }
  }, [applyMe]);

  useEffect(() => { void refresh(); }, [refresh]);

  // 어느 요청이든 401이면 로그인 화면으로 보낸다.
  useEffect(() => {
    onUnauthorized(() => { setCsrfToken(""); setUser(null); setLocked(false); setStatus("anon"); });
    return () => onUnauthorized(null);
  }, []);

  const afterStep = useCallback(async (r: LoginResp) => {
    if (r.csrf_token) setCsrfToken(r.csrf_token);
    const step = r.next;
    if (step === "mfa") { setSentTo(r.sent_to ?? ""); setStatus("mfa"); }
    else if (step === "password") { if (r.user) { setUser(r.user); syncServerToday(r.user.today); } setStatus("password"); }
    else await refresh();
  }, [refresh]);

  const value = useMemo<AuthValue>(() => ({
    status, sentTo, user, lockMinutes, locked, setLocked,
    login: async (userId, password) => { await afterStep(await post<LoginResp>("auth/login", { user_id: userId, password })); },
    verifyMfa: async (code) => { await afterStep(await post<LoginResp>("auth/mfa", { code })); },
    changePassword: async (current, next) => {
      await post("auth/password", { current_password: current, new_password: next });
      // 강제 변경 뒤에는 새 세션 상태를 다시 받는다.
      await refresh();
    },
    logout: async () => {
      try { await post("auth/logout"); } catch { /* 이미 끝난 세션이어도 로그인 화면으로 간다 */ }
      setCsrfToken(""); setUser(null); setLocked(false); setStatus("anon");
    },
    // 세션은 그대로 두고 비밀번호만 다시 확인한다(규격 2.0절). 403은 호출한 쪽이 문구를 보이고, 401은 전역 처리가 로그인 화면으로 보낸다.
    unlock: async (password) => {
      const r = await post<{ csrf_token?: string }>("auth/unlock", { password });
      if (r?.csrf_token) setCsrfToken(r.csrf_token);
      setLocked(false);
    },
  }), [status, sentTo, user, lockMinutes, locked, afterStep, refresh]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthValue {
  const v = useContext(Ctx);
  if (!v) throw new Error("AuthProvider 안에서만 쓸 수 있습니다.");
  return v;
}
