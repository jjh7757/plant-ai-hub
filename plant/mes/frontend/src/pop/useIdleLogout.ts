import { useEffect, useRef } from "react";

/**
 * 무입력 자동 로그아웃 타이머. minutes는 서버가 준 값(pop.idle_logout_min).
 * 서버의 SY.POP.IDLE이 같은 기준으로 세션을 끝내므로 이것은 화면을 먼저 P01-02로 돌리는 용도다(01 7.5절).
 * 화면 입력(누름·키·스크롤)이 있으면 시계를 다시 시작한다. 서버의 무입력 시각은 POP API 호출로 갱신된다.
 */
export function useIdleLogout(minutes: number, onIdle: () => void, enabled = true) {
  const cb = useRef(onIdle);
  cb.current = onIdle;
  useEffect(() => {
    if (!enabled || !(minutes > 0)) return;
    let timer: ReturnType<typeof setTimeout>;
    const reset = () => {
      clearTimeout(timer);
      timer = setTimeout(() => cb.current(), minutes * 60_000);
    };
    const events = ["pointerdown", "keydown", "touchstart", "wheel"] as const;
    events.forEach((e) => window.addEventListener(e, reset, { passive: true }));
    reset();
    return () => {
      clearTimeout(timer);
      events.forEach((e) => window.removeEventListener(e, reset));
    };
  }, [minutes, enabled]);
}
