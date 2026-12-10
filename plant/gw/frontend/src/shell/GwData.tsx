// 로그인한 뒤 머리 띠·왼쪽 메뉴가 같이 쓰는 값: 메뉴(sy/menu), 결재함 건수, 알림함 안 읽은 수, 부재 배지.
import { get, useAuth, type MenuNode, type ProcMenu } from "@plant/ui";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { settingsLeaves, type BoxCountsResp, type BoxFolder, type BoxCode, type SyMenuResp } from "../api";

export interface AbsenceBadge { text: string; absence_seq: number; from_date: string; to_date: string; delegate_emp_no: string | null }

interface GwDataValue {
  menu: MenuNode[];
  procMenus: ProcMenu[];
  menuLoaded: boolean;
  menuErr: string;
  /** `설정` 탭을 보일지. 읽을 수 있는 관리 화면이 하나라도 있어야 한다 */
  hasSettings: boolean;
  counts: Partial<Record<BoxCode, number>>;
  folders: BoxFolder[];
  unread: number;
  /** 지금 부재 중이면 02의 배지(머리 띠 이름 옆), 아니면 null */
  absence: AbsenceBadge | null;
  reloadCounts: () => void;
}

const Ctx = createContext<GwDataValue | null>(null);
/** 01 3.4절 `db.count_refresh_sec`의 기본값. 서버가 값을 주면 바꾼다. */
const REFRESH_MS = 60_000;

export function GwDataProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const [menu, setMenu] = useState<MenuNode[]>([]);
  const [procMenus, setProcMenus] = useState<ProcMenu[]>([]);
  const [menuLoaded, setMenuLoaded] = useState(false);
  const [menuErr, setMenuErr] = useState("");
  const [counts, setCounts] = useState<BoxCountsResp["counts"]>({});
  const [folders, setFolders] = useState<BoxFolder[]>([]);
  const [unread, setUnread] = useState(0);
  const [absence, setAbsence] = useState<AbsenceBadge | null>(null);
  const [tick, setTick] = useState(0);
  const uid = user?.user_id;

  useEffect(() => {
    let live = true;
    get<SyMenuResp>("sy/menu")
      .then((r) => { if (live) { setMenu(r.menu ?? []); setProcMenus(r.proc_menus ?? []); setMenuErr(""); } })
      .catch((e) => { if (live) setMenuErr(e instanceof Error ? e.message : "메뉴를 받지 못했습니다."); })
      .finally(() => { if (live) setMenuLoaded(true); });
    return () => { live = false; };
  }, [uid]);

  // 건수와 안 읽은 수는 60초마다 다시 읽는다. 실패해도 화면을 막지 않고 값을 비운다.
  useEffect(() => {
    let live = true;
    const load = () => {
      get<BoxCountsResp>("ap/boxes/counts").then((r) => { if (live) { setCounts(r.counts ?? {}); setFolders(r.folders ?? []); } }).catch(() => {});
      get<{ unread: number }>("nt/inbox/unread").then((r) => { if (live) setUnread(r.unread ?? 0); }).catch(() => {});
      get<{ absence: AbsenceBadge | null }>("me").then((r) => { if (live) setAbsence(r.absence ?? null); }).catch(() => { if (live) setAbsence(null); });
    };
    load();
    const t = setInterval(load, REFRESH_MS);
    return () => { live = false; clearInterval(t); };
  }, [uid, tick]);

  const reloadCounts = useCallback(() => setTick((n) => n + 1), []);
  const value = useMemo<GwDataValue>(() => ({
    menu, procMenus, menuLoaded, menuErr, hasSettings: settingsLeaves(menu).length > 0, counts, folders, unread, absence, reloadCounts,
  }), [menu, procMenus, menuLoaded, menuErr, counts, folders, unread, absence, reloadCounts]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useGwData(): GwDataValue {
  const v = useContext(Ctx);
  if (!v) throw new Error("GwDataProvider 안에서만 쓸 수 있습니다.");
  return v;
}
