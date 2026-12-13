// 로그인한 사람의 그룹·메뉴(`GET /api/v1/sy/me`)와 안 읽은 알림 수. 메뉴는 서버가 그룹으로 정한다(01 2.2절).
import { get } from "@plant/ui";
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import type { MeResp } from "../api";

interface MeValue { me: MeResp | null; error: string; reload: () => Promise<void> }

const Ctx = createContext<MeValue | null>(null);

export function MeProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<MeResp | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async (auto: boolean) => {
    try { const r = await get<MeResp>(`sy/me${auto ? "?auto=1" : ""}`); setMe(r); setError(""); } catch (e) { setError(e instanceof Error ? e.message : "내 정보를 받지 못했습니다."); }
  }, []);
  const reload = useCallback(() => load(false), [load]);
  useEffect(() => {
    void reload();
    const t = setInterval(() => void load(true), 60_000); // 알림 수를 1분마다 다시 받는다. auto: 로그인 시간을 늘리지 않는다
    return () => clearInterval(t);
  }, [load, reload]);
  return <Ctx.Provider value={{ me, error, reload }}>{children}</Ctx.Provider>;
}

export function useMe(): MeValue {
  const v = useContext(Ctx);
  if (!v) throw new Error("MeProvider 안에서만 쓸 수 있습니다.");
  return v;
}
