// 01-05 알림함 (01 5.5절): 알림 카드 목록. 카드는 제목, 머리 줄, 항목 줄, [자세히 보기]로 이루어진다.
// 서버가 준 글자는 글자로만 그린다(HTML로 넣지 않는다). 링크에는 토큰이 없고 누르면 로그인·열람 판정을 다시 거친다.
import { get, post, useDialogs } from "@plant/ui";
import { useCallback, useEffect, useState } from "react";
import { useGwData } from "../shell/GwData";
import { Badge, type BadgeTone } from "../parts/Badge";
import { SafeLink } from "../parts/SafeLink";
import { errMsg, fmtDateTime, qs } from "../lib/format";

interface Card { title: string; head: string; lines: { label: string; value: string }[]; button: string }
interface Item {
  item_seq: number; created_at: string; importance: string | null; rule_cd: string; rule_name: string; card: Card;
  link_url: string | null; read_at: string | null; remind_round: number; closed: boolean;
}
interface InboxResp { items: Item[]; unread: number; total: number }

const PAGE = 50;
const IMPORTANCE_TONE: Record<string, BadgeTone> = { 긴급: "danger", 높음: "warn", 중요: "warn" };

export default function Inbox() {
  const { notify } = useDialogs();
  const { reloadCounts, unread: headerUnread } = useGwData();
  const [data, setData] = useState<InboxResp | null>(null);
  const [err, setErr] = useState("");
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [rule, setRule] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [limit, setLimit] = useState(PAGE);
  const [rules, setRules] = useState<Map<string, string>>(new Map());

  const load = useCallback(() => {
    get<InboxResp>(`nt/inbox${qs({ unread_only: unreadOnly, rule_cd: rule, from, to, limit })}`)
      .then((r) => {
        setData(r); setErr("");
        // 알림 이름 목록은 본 적 있는 규칙을 모은다
        setRules((m) => { const n = new Map(m); r.items.forEach((i) => n.set(i.rule_cd, i.rule_name)); return n; });
      })
      .catch((e) => setErr(errMsg(e, "알림을 받지 못했습니다.")));
  }, [unreadOnly, rule, from, to, limit]);
  useEffect(() => { load(); }, [load]);
  // 종 아이콘의 숫자가 바뀌었으면(다른 곳에서 읽음 처리) 목록도 다시 읽는다
  useEffect(() => { if (data && data.unread !== headerUnread) load(); }, [headerUnread]); // eslint-disable-line react-hooks/exhaustive-deps

  async function markRead(seq: number) {
    try { await post(`nt/inbox/${seq}/read`); load(); reloadCounts(); } catch (e) { notify(errMsg(e), "error"); }
  }
  async function markAll() {
    try { await post("nt/inbox/read-all"); load(); reloadCounts(); } catch (e) { notify(errMsg(e), "error"); }
  }

  return (
    <div className="mx-auto max-w-[860px] p-3" data-screen="01-05">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h1 className="mr-2 text-[15px] font-semibold">알림함</h1>
        <span className="text-ink-2">안 읽은 알림 {data?.unread ?? 0}건</span>
        <span className="flex-1" />
        <button className="btn" disabled={!data?.unread} onClick={() => void markAll()}>모두 읽음</button>
      </div>
      <div className="panel mb-3 flex flex-wrap items-center gap-x-4 gap-y-2 p-2">
        <label className="flex items-center gap-1"><input type="checkbox" checked={unreadOnly} onChange={(e) => { setUnreadOnly(e.target.checked); setLimit(PAGE); }} />안 읽은 것만</label>
        <label className="flex items-center gap-1">알림 이름
          <select className="inp !w-auto" value={rule} onChange={(e) => { setRule(e.target.value); setLimit(PAGE); }}>
            <option value="">전체</option>
            {[...rules].map(([cd, nm]) => <option key={cd} value={cd}>{nm}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-1">기간
          <input className="inp !w-[130px]" type="date" aria-label="시작일" value={from} onChange={(e) => { setFrom(e.target.value); setLimit(PAGE); }} />
          ~
          <input className="inp !w-[130px]" type="date" aria-label="끝일" value={to} onChange={(e) => { setTo(e.target.value); setLimit(PAGE); }} />
        </label>
      </div>
      {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
      {!data && !err && <div className="text-ink-2">불러오는 중...</div>}
      {data && data.items.length === 0 && <div className="panel p-6 text-center text-ink-2">알림이 없습니다.</div>}
      <ul className="space-y-2">
        {data?.items.map((it) => {
          const isNew = !it.read_at;
          return (
            <li key={it.item_seq} className={`panel border-l-[3px] p-3 ${isNew ? "border-l-accent" : "border-l-line"}`}>
              <div className="mb-1 flex flex-wrap items-center gap-2 text-[12px] text-ink-2">
                <span>{fmtDateTime(it.created_at)}</span>
                {it.importance && <Badge tone={IMPORTANCE_TONE[it.importance] ?? "neutral"}>{it.importance}</Badge>}
                {it.remind_round > 0 && <Badge tone="warn">다시 알림 {it.remind_round}회째</Badge>}
                {it.closed && <Badge>처리됨</Badge>}
                <span className="flex-1" />
                {isNew ? <button className="btn" onClick={() => void markRead(it.item_seq)}>읽음</button> : <span>읽음 {fmtDateTime(it.read_at)}</span>}
              </div>
              <div className={`text-[14px] ${isNew ? "font-semibold" : ""}`}>{it.card.title}</div>
              {it.card.head && <div className="mt-0.5">{it.card.head}</div>}
              {it.card.lines.length > 0 && (
                <dl className="mt-2 border-t border-line-soft pt-2">
                  {it.card.lines.map((ln, i) => (
                    <div key={i} className="flex gap-3 py-0.5"><dt className="w-[84px] shrink-0 text-ink-2">{ln.label}</dt><dd className="min-w-0 break-words">{ln.value}</dd></div>
                  ))}
                </dl>
              )}
              {it.link_url && (
                <div className="mt-2">
                  <SafeLink href={it.link_url} className="btn inline-flex items-center" onClick={() => { if (isNew) void markRead(it.item_seq); }}>{it.card.button || "자세히 보기"}</SafeLink>
                </div>
              )}
            </li>
          );
        })}
      </ul>
      {data && data.total > data.items.length && (
        <div className="py-3 text-center"><button className="btn" onClick={() => setLimit((n) => n + PAGE)}>더 보기 ({data.items.length}/{data.total})</button></div>
      )}
    </div>
  );
}
