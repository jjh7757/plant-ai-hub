// 설정 링크의 일회용 토큰(`/setup#토큰`, hub/modules/sy/services.py issue_setup_link)을 이 탭의 sessionStorage로 옮긴다.
// 토큰은 요청 본문으로만 서버에 간다(`POST /api/v1/auth/setup`). 쿼리에 싣지 않는다.
const SETUP_KEY = "hub.setup.token";

export function captureSetupToken(): void {
  const { pathname, search, hash } = window.location;
  if (pathname !== "/setup" || hash.length < 2) return;
  try { sessionStorage.setItem(SETUP_KEY, decodeURIComponent(hash.slice(1))); } catch { return; }
  window.history.replaceState(window.history.state, "", pathname + search);
}

export const readSetupToken = () => sessionStorage.getItem(SETUP_KEY);
export const clearSetupToken = () => sessionStorage.removeItem(SETUP_KEY);
