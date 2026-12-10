// 03-01 결재 진행 현황 — 카드 네 장, 결재할 문서, 진행 탭, 자주 쓰는 양식, 부재 안내(03 5.1절).
import { get } from "@plant/ui";
import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { DocRows, rowPath } from "../approval/DocRows";
import type { HomeResp } from "../approval/types";
import { errMsg } from "../lib/format";
import { Badge } from "../parts/Badge";
import { TabStrip } from "../parts/TabStrip";
import { useGwData } from "../shell/GwData";

const TABS = ["전체", "상신", "승인", "참조/열람"] as const;
type Tab = (typeof TABS)[number];
const TAB_BOX: Record<Tab, string | null> = { 전체: null, 상신: "진행상신", 승인: "진행승인", "참조/열람": "진행참조열람" };
/** 03 5.1절 `db.count_refresh_sec` 기본값 */
const REFRESH_MS = 60_000;

export default function ApprovalHome() {
  const navigate = useNavigate();
  const { reloadCounts } = useGwData();
  const [home, setHome] = useState<HomeResp | null>(null);
  const [err, setErr] = useState("");
  const [tab, setTab] = useState<Tab>("전체");

  const load = useCallback(() => {
    get<HomeResp>("ap/home").then((r) => { setHome(r); setErr(""); reloadCounts(); }).catch((e) => setErr(errMsg(e)));
  }, [reloadCounts]);
  useEffect(() => {
    load();
    const t = setInterval(load, REFRESH_MS); // 화면이 열려 있으면 60초마다 숫자를 다시 읽는다(5.1절 규칙 ③)
    return () => clearInterval(t);
  }, [load]);

  const more = TAB_BOX[tab];
  return (
    <div className="p-3" data-screen="03-01">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <h1 className="mr-auto text-[15px] font-semibold">결재 진행 현황</h1>
        {home?.absence && <Badge tone="warn">{home.absence.text}</Badge>}
        {home?.quick_forms.map((f) => (
          <button key={f.form_seq} className="btn" onClick={() => navigate(`/approval/compose?form=${f.form_seq}`)}>{f.form_name}</button>
        ))}
        <Link to="/approval/settings/absence" className="btn inline-flex items-center">부재설정</Link>
      </div>
      {err && <div className="mb-2 text-danger" role="alert">{err}</div>}

      <div className="mb-4 grid grid-cols-2 gap-2 md:grid-cols-4">
        {(home?.cards ?? []).map((c) => (
          <Link key={c.box} to={`/approval/box/${encodeURIComponent(c.box)}`} className="panel block px-3 py-2 hover:bg-head">
            <div className="text-ink-2">{c.name}</div>
            <div className="text-[22px] font-semibold leading-tight text-accent">{c.count}</div>
          </Link>
        ))}
      </div>

      <section className="mb-5" aria-labelledby="home-pending">
        <div className="mb-1 flex items-center justify-between">
          <h2 id="home-pending" className="font-semibold">결재할 문서</h2>
          <Link to="/approval/box/결재할문서" className="text-accent hover:underline">더보기</Link>
        </div>
        <DocRows rows={home?.pending ?? []} atLabel="도착 일시" empty={home ? "결재할 문서가 없습니다" : "불러오는 중입니다."}
          onOpen={(r) => navigate(rowPath(r))} />
      </section>

      <section aria-labelledby="home-progress">
        <h2 id="home-progress" className="mb-1 font-semibold">진행</h2>
        <TabStrip tabs={TABS.map((t) => ({ id: t, label: t }))} value={tab} onChange={setTab} />
        <div className="pt-2">
          <DocRows rows={home?.progress[tab] ?? []} atLabel="최근 처리 일시" empty="진행 중인 문서가 없습니다." onOpen={(r) => navigate(rowPath(r))} />
          {more && <div className="mt-1 text-right"><Link to={`/approval/box/${encodeURIComponent(more)}`} className="text-accent hover:underline">더보기</Link></div>}
        </div>
      </section>
    </div>
  );
}
