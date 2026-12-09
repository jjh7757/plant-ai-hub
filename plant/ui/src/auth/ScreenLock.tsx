// 화면 잠금: 정해진 시간 입력이 없으면 화면을 가리고 비밀번호를 다시 넣어야 푼다.
// 아래 화면은 그대로 두고(입력하던 값 유지) 위에 불투명한 막을 씌운다.
import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError } from "../api/client";
import { useAuth } from "./AuthProvider";

export function ScreenLock() {
  const { lockMinutes, locked, setLocked, unlock, logout, user } = useAuth();
  const last = useRef(Date.now());
  const [pw, setPw] = useState("");
  const [err, setErr] = useState("");

  useEffect(() => {
    if (!lockMinutes || locked) return;
    last.current = Date.now();
    const touch = () => { last.current = Date.now(); };
    const evs = ["mousedown", "keydown", "wheel", "touchstart", "mousemove"] as const;
    evs.forEach((e) => window.addEventListener(e, touch, { passive: true }));
    const t = setInterval(() => {
      if (Date.now() - last.current >= lockMinutes * 60_000) setLocked(true);
    }, 2000);
    return () => { evs.forEach((e) => window.removeEventListener(e, touch)); clearInterval(t); };
  }, [lockMinutes, locked, setLocked]);

  if (!locked) return null;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setErr("");
    try { await unlock(pw); setPw(""); }
    catch (x) { setErr(x instanceof ApiError || x instanceof Error ? x.message : "풀지 못했습니다."); }
  }
  return (
    <div className="fixed inset-0 z-[90] flex items-center justify-center bg-ground" role="dialog" aria-label="화면 잠금">
      <form className="panel w-[320px] p-4" onSubmit={submit}>
        <div className="mb-1 text-[14px] font-semibold">화면이 잠겼습니다</div>
        <p className="mb-3 text-ink-2">{user?.name}님, 한동안 입력이 없어 화면을 잠갔습니다. 비밀번호를 입력하면 이어서 쓸 수 있습니다.</p>
        <input className="inp mb-2" type="password" autoFocus placeholder="비밀번호" value={pw} onChange={(e) => setPw(e.target.value)} />
        {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
        <div className="flex justify-end gap-1.5">
          <button type="button" className="btn" onClick={() => void logout()}>로그아웃</button>
          <button className="btn btn-primary" disabled={!pw}>잠금 해제</button>
        </div>
      </form>
    </div>
  );
}
