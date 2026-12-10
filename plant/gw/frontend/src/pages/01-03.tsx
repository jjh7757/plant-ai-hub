// 01-03 대시보드 (01 5.3절): 사용자 카드, 바로가기 줄, 전자결재 위젯. 2차의 위젯설정(01-27)은 만들지 않는다.
import { Modal, get, api, useDialogs } from "@plant/ui";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";
import { useGwData } from "../shell/GwData";
import { Avatar } from "../parts/Avatar";
import { SafeLink } from "../parts/SafeLink";
import { StatusBadge } from "../parts/StatusBadge";
import { fmtDateTime, errMsg } from "../lib/format";

interface DashUser { name: string; label: string; initial: string; rank: string | null; duty: string | null; dept_name: string | null; emp_no: string }
interface Shortcut { shortcut_seq: number; kind: "시스템" | "선택"; label: string; url: string; new_tab: boolean; removable: boolean }
interface WidgetItem { doc_id: string; status_badge: string; title: string; form_name: string; drafter_label: string; dept_name: string | null; at: string; via_delegate: boolean; url: string }
interface Dash {
  user: DashUser;
  counts: { pending: number; progress: number };
  widget: { rows: number; tabs: { box: string; name: string; items: WidgetItem[] }[] };
  shortcuts: Shortcut[];
  refresh_sec: number;
  links: { pending: string; progress: string; more: string };
}
interface ShortcutList {
  system: Shortcut[];
  selected: { shortcut_seq: number; label: string; url: string; new_tab: boolean; sort_order: number }[];
  available: { shortcut_seq: number; label: string; url: string; new_tab: boolean; sort_order: number }[];
}

export default function Dashboard() {
  const { reloadCounts } = useGwData();
  const [d, setD] = useState<Dash | null>(null);
  const [err, setErr] = useState("");
  const [tab, setTab] = useState(0);
  const [picker, setPicker] = useState(false);

  const load = useCallback(() => {
    get<Dash>("dashboard").then((r) => { setD(r); setErr(""); }).catch((e) => setErr(errMsg(e, "대시보드를 받지 못했습니다.")));
  }, []);
  useEffect(() => { load(); }, [load]);
  // 창이 열려 있는 동안 서버가 알려 준 초마다 다시 읽는다(01 5.3절 규칙).
  const sec = d?.refresh_sec ?? 60;
  useEffect(() => {
    const t = setInterval(load, Math.max(10, sec) * 1000);
    return () => clearInterval(t);
  }, [load, sec]);

  if (err && !d) return <div className="p-6 text-danger" role="alert">{err}</div>;
  if (!d) return <div className="p-6 text-ink-2">불러오는 중...</div>;
  const active = d.widget.tabs[tab] ?? d.widget.tabs[0];

  return (
    <div className="mx-auto max-w-[1100px] space-y-3 p-3" data-screen="01-03">
      {err && <div className="text-danger" role="alert">{err}</div>}
      <div className="grid gap-3 md:grid-cols-[300px_1fr]">
        <section className="panel p-3" aria-label="사용자 카드">
          <div className="flex items-center gap-3">
            <Avatar name={d.user.initial || d.user.name} size={48} />
            <div className="min-w-0">
              <div className="truncate text-[15px] font-semibold">{d.user.label}</div>
              <div className="truncate text-ink-2">{d.user.dept_name}</div>
            </div>
          </div>
          <div className="mt-3 grid grid-cols-2 gap-2 text-center">
            <Link to={d.links.pending} className="border border-line-soft py-2 hover:bg-head" aria-label={`결재대기 ${d.counts.pending}건`}>
              <div className="text-ink-2">결재대기</div><div className="text-[20px] font-semibold text-accent">{d.counts.pending}</div>
            </Link>
            <Link to={d.links.progress} className="border border-line-soft py-2 hover:bg-head" aria-label={`진행중 ${d.counts.progress}건`}>
              <div className="text-ink-2">진행중</div><div className="text-[20px] font-semibold text-accent">{d.counts.progress}</div>
            </Link>
          </div>
        </section>

        <section className="panel p-3" aria-label="바로가기">
          <div className="mb-2 font-semibold">바로가기</div>
          <div className="flex flex-wrap gap-2">
            {d.shortcuts.map((s) => (
              <SafeLink key={s.shortcut_seq} href={s.url} newTab={s.new_tab} className="btn inline-flex items-center">{s.label}</SafeLink>
            ))}
            <button className="btn" aria-label="바로가기 붙이기·떼기" title="바로가기 붙이기·떼기" onClick={() => setPicker(true)}>+</button>
          </div>
        </section>
      </div>

      <section className="panel" aria-label="전자결재 위젯">
        <div className="flex items-center justify-between border-b border-line-soft px-3 py-1.5">
          <span className="font-semibold">전자결재</span>
          <Link to={d.links.more} className="text-accent underline">더보기</Link>
        </div>
        <div className="tab-strip px-2 pt-1 flex-wrap" role="tablist">
          {d.widget.tabs.map((t, i) => (
            <button key={t.box} role="tab" aria-selected={i === tab} className={`tab ${i === tab ? "on" : ""}`} onClick={() => setTab(i)}>
              {t.name}{t.items.length ? ` ${t.items.length}` : ""}
            </button>
          ))}
        </div>
        <ul>
          {active?.items.length === 0 && <li className="px-3 py-6 text-center text-ink-2">문서가 없습니다.</li>}
          {active?.items.map((it) => (
            <li key={it.doc_id} className="border-b border-line-soft last:border-b-0">
              <SafeLink href={it.url} className="flex flex-col gap-1 px-3 py-2 hover:bg-[#f7f8f9] sm:flex-row sm:items-center sm:gap-3">
                <span className="flex min-w-0 items-center gap-2 sm:flex-1">
                  <StatusBadge status={it.status_badge} />
                  <span className="truncate font-semibold">{it.title}</span>
                  {it.via_delegate && <span className="shrink-0 text-[11px] text-ink-2">(대결)</span>}
                </span>
                <span className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-0.5 text-[12px] text-ink-2">
                  <span className="rounded-sm border border-line px-1.5">{it.form_name}</span>
                  <span>{it.drafter_label}</span>
                  <span>{fmtDateTime(it.at)}</span>
                </span>
              </SafeLink>
            </li>
          ))}
        </ul>
      </section>

      {picker && <ShortcutPicker onClose={() => setPicker(false)} onChanged={() => { load(); reloadCounts(); }} />}
    </div>
  );
}

/** `+`: 선택 링크를 붙이고 뗀다. 사원은 주소를 넣지 못하고 관리자가 등록한 것만 붙인다. */
function ShortcutPicker({ onClose, onChanged }: { onClose: () => void; onChanged: () => void }) {
  const { notify } = useDialogs();
  const [list, setList] = useState<ShortcutList | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { get<ShortcutList>("me/shortcuts").then(setList).catch((e) => setErr(errMsg(e))); }, []);

  async function change(method: "POST" | "DELETE", seq: number) {
    try { setList(await api<ShortcutList>(method, `me/shortcuts/${seq}`)); onChanged(); }
    catch (e) { notify(errMsg(e), "error"); }
  }
  return (
    <Modal title="바로가기 붙이기·떼기" onClose={onClose} width={420} footer={<button className="btn" onClick={onClose}>닫기</button>}>
      {err && <div className="text-danger" role="alert">{err}</div>}
      {!list && !err && <div className="text-ink-2">불러오는 중...</div>}
      {list && (
        <div className="space-y-3">
          <div>
            <div className="mb-1 font-semibold">붙인 바로가기</div>
            {list.selected.length === 0 && <div className="text-ink-2">붙인 것이 없습니다.</div>}
            {list.selected.map((s) => (
              <div key={s.shortcut_seq} className="flex items-center justify-between border-b border-line-soft py-1">
                <span>{s.label}</span><button className="btn" onClick={() => void change("DELETE", s.shortcut_seq)}>떼기</button>
              </div>
            ))}
          </div>
          <div>
            <div className="mb-1 font-semibold">붙일 수 있는 바로가기</div>
            {list.available.length === 0 && <div className="text-ink-2">더 붙일 것이 없습니다.</div>}
            {list.available.map((s) => (
              <div key={s.shortcut_seq} className="flex items-center justify-between border-b border-line-soft py-1">
                <span>{s.label}</span><button className="btn btn-primary" onClick={() => void change("POST", s.shortcut_seq)}>붙이기</button>
              </div>
            ))}
          </div>
          <div className="text-[12px] text-ink-2">시스템 링크({list.system.map((s) => s.label).join("·")})는 모두에게 보이고 뗄 수 없습니다.</div>
        </div>
      )}
    </Modal>
  );
}
