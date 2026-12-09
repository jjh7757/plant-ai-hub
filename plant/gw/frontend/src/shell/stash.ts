// 주소의 # 조각에 실려 오는 일회용 토큰을 그 탭의 sessionStorage로 옮기고 주소에서 지운다.
// 조각은 서버와 프록시 기록, Referer에 남지 않는다. 토큰을 쿼리에 싣지 않는다(개요 9.3절, 01 4.4절).
const COMPOSE_PATH = /^\/approval\/compose\/erp\/([^/]+)\/?$/;
const SETUP_KEY = "gw.setup.token";

export const composeTokenKey = (draftNo: string) => `gw.compose.token.${draftNo}`;

export function captureHashTokens(): void {
  const { pathname, search, hash } = window.location;
  if (hash.length < 2) return;
  let token: string;
  try { token = decodeURIComponent(hash.slice(1)); } catch { return; }
  const m = COMPOSE_PATH.exec(pathname);
  if (m) sessionStorage.setItem(composeTokenKey(decodeURIComponent(m[1])), token);
  else if (pathname === "/setup") sessionStorage.setItem(SETUP_KEY, token);
  else return;
  window.history.replaceState(window.history.state, "", pathname + search);
}

/** 03-03 연동 작성 화면이 읽는다. 로그인을 거쳐 돌아와도 같은 탭이면 남아 있다. */
export const readComposeToken = (draftNo: string) => sessionStorage.getItem(composeTokenKey(draftNo));
export const readSetupToken = () => sessionStorage.getItem(SETUP_KEY);
export const clearSetupToken = () => sessionStorage.removeItem(SETUP_KEY);
