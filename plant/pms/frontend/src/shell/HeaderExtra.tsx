// 상단 띠에 들어가는 PMS 부품: 알림 종, 통합 검색창, 내 프로필 (설계서 00 2.3절, 01 5.2·5.3·5.19절).
import { get, post, useShell } from "@plant/ui";
import { useCallback, useEffect, useRef, useState } from "react";
import { bellLabel, linkToScreen, markRead, searchTerm, unreadAfterRead, type BellItem } from "../logic/header";

// 메뉴에 잎으로 없는 화면(menu_cd가 비어 있는 01-02·01-03·01-19)은 주소를 직접 알려 준다. 앞은 apiBase 기준이다.
const HIDDEN = {
  profile: { programId: "01-02", apiPrefix: "sy/01-02", title: "내 프로필" },
  alerts: { programId: "01-03", apiPrefix: "sy/01-03", title: "알림 목록" },
  search: { programId: "01-19", apiPrefix: "sy/01-19", title: "통합 검색 결과" },
} as const;

const POLL_MS = 60_000;
const IMPORTANCE_BAR: Record<string, string> = { 긴급: "#b3261e", 높음: "#c77700", 보통: "#8d939a" };

export function HeaderExtra() {
  return (
    <>
      <SearchBox />
      <Bell />
      <ProfileButton />
    </>
  );
}

function ProfileButton() {
  const shell = useShell();
  return <button className="btn" style={{ height: 22 }} onClick={() => shell.openScreen(HIDDEN.profile)}>내 프로필</button>;
}

function SearchBox() {
  const shell = useShell();
  const [q, setQ] = useState("");
  const [warn, setWarn] = useState(false);
  function go() {
    const term = searchTerm(q);
    if (!term) { setWarn(true); return; }
    setWarn(false);
    shell.openScreen({ ...HIDDEN.search, cond: { q: term }, title: `검색: ${term}` });
  }
  return (
    <span className="relative flex items-center">
      <input className="inp" style={{ width: 200, height: 22, color: "var(--color-ink)" }} placeholder="통합 검색 (두 글자 이상, Enter)" aria-label="통합 검색"
        value={q} onChange={(e) => { setQ(e.target.value); setWarn(false); }}
        onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing) go(); }} />
      {warn && <span className="absolute left-0 top-[24px] z-50 whitespace-nowrap border border-line bg-warn-soft px-1.5 py-0.5 text-ink" role="alert">검색어는 두 글자 이상 넣으세요.</span>}
    </span>
  );
}

function Bell() {
  const shell = useShell();
  const [unread, setUnread] = useState(0);
  const [items, setItems] = useState<BellItem[]>([]);
  const [open, setOpen] = useState(false);
  const [err, setErr] = useState("");
  const box = useRef<HTMLDivElement>(null);

  // 안 읽은 수는 처음과 60초마다 다시 가져온다.
  const refreshCount = useCallback(() => {
    get<{ unread_count: number }>("nt/items?unread=1").then((r) => setUnread(r.unread_count ?? 0)).catch(() => undefined);
  }, []);
  useEffect(() => {
    refreshCount();
    const t = setInterval(refreshCount, POLL_MS);
    return () => clearInterval(t);
  }, [refreshCount]);

  const loadItems = useCallback(() => {
    setErr("");
    get<{ unread_count: number; items: BellItem[] }>("nt/items")
      .then((r) => { setItems(r.items ?? []); setUnread(r.unread_count ?? 0); })
      .catch((e) => setErr(e instanceof Error ? e.message : "알림을 받지 못했습니다."));
  }, []);

  useEffect(() => {
    if (!open) return;
    loadItems();
    const h = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    window.addEventListener("mousedown", h);
    window.addEventListener("keydown", k);
    return () => { window.removeEventListener("mousedown", h); window.removeEventListener("keydown", k); };
  }, [open, loadItems]);

  async function read(ids: number[] | null) {
    try {
      await post("nt/items/read", ids ? { item_seqs: ids } : { all: true });
      setUnread((u) => unreadAfterRead(u, items, ids));
      setItems((l) => markRead(l, ids));
      refreshCount();
    } catch (e) { setErr(e instanceof Error ? e.message : "읽음 처리하지 못했습니다."); }
  }

  async function clickItem(i: BellItem) {
    if (!i.read) await read([i.item_seq]);
    const t = linkToScreen(i.link_url);
    if (t) { setOpen(false); shell.openScreen({ programId: t.programId, cond: t.cond }); }
  }

  const label = bellLabel(unread);
  return (
    <div ref={box} className="relative">
      <button className="btn relative" style={{ height: 22 }} aria-label={label ? `알림 ${label}건` : "알림"} aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        알림
        {label && (
          <span className="ml-1 inline-block min-w-[16px] rounded-full px-1 text-center text-[11px] font-semibold leading-[16px] text-white" style={{ background: "#b3261e" }} data-testid="bell-count">{label}</span>
        )}
      </button>
      {open && (
        <div className="absolute right-0 top-[26px] z-50 w-[380px] border border-line bg-panel text-ink" role="dialog" aria-label="최근 알림">
          <div className="flex items-center gap-1 border-b border-line-soft bg-head px-2 py-1">
            <span className="font-semibold">최근 알림</span><span className="flex-1" />
            <button className="btn" disabled={unread === 0} onClick={() => void read(null)}>모두 읽음</button>
            <button className="btn" onClick={() => { setOpen(false); shell.openScreen(HIDDEN.alerts); }}>전체 보기</button>
          </div>
          <div className="max-h-[420px] overflow-auto">
            {err && <div className="p-2 text-danger" role="alert">{err}</div>}
            {!err && items.length === 0 && <div className="p-3 text-ink-2">알림이 없습니다.</div>}
            {items.map((i) => (
              <button key={i.item_seq} className="flex w-full gap-2 border-b border-line-soft px-2 py-1.5 text-left hover:bg-head" onClick={() => void clickItem(i)}>
                <span className="w-[3px] shrink-0" style={{ background: IMPORTANCE_BAR[i.importance ?? ""] ?? "#cfd3d8" }} aria-hidden />
                <span className="min-w-0 flex-1">
                  <span className={`block ${i.read ? "text-ink-2" : "font-semibold"}`} style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{i.message}</span>
                  <span className="block text-[11px] text-ink-2">
                    {[i.pjt_no, i.created_at?.slice(0, 16).replace("T", " "), (i.merged_count ?? 1) > 1 ? `같은 알림 ${i.merged_count}건` : ""].filter(Boolean).join("  ·  ")}
                  </span>
                </span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
