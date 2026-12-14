// H15 경보 조사(IT-OPS): 조사 에이전트가 올린 기록, 조사한 경보, 근거, 사람의 판정(AI 02 9절).
// 원인 후보와 가능성은 에이전트의 규칙이 정한 것이고 확정이 아니다. 맞았는지는 사람이 남기고, 원인별로 세어 규칙을 고칠 근거로 쓴다.
import { get, post, useDialogs } from "@plant/ui";
import { useState } from "react";
import { useNavigate, useParams } from "react-router";
import type { InvestigationDetail, InvestigationRow, VerdictCount } from "../api";
import { normalizeSections, splitCauses, type Section } from "../lib/briefing";
import { dt } from "../lib/format";
import { label } from "../lib/status";
import { Evidence, SectionView } from "../parts/Report";
import { Badge, Block, Empty, ErrorLine, Info, PageTitle, Refresh, Tabs, errText, useLoad } from "../parts/Parts";

const VERDICTS = ["맞음", "다름", "모름"] as const;
const stateOf = (v: { status: string; verdict: string | null }) => (v.status === "완료" ? v.verdict ?? "판정 전" : v.status);
const TABS = [{ key: "summary", label: "요약" }, { key: "timeline", label: "시간 순서" }, { key: "evidence", label: "근거 자료" }] as const;

export default function Investigations() {
  const { seq } = useParams();
  return seq ? <Detail key={seq} seq={Number(seq)} /> : <List />;
}

function List() {
  const navigate = useNavigate();
  const { data, error, loading, reload } = useLoad(() => get<{ investigations: InvestigationRow[]; verdicts: VerdictCount[] }>("op/investigations"), []);
  const [tab, setTab] = useState<"list" | "stat">("list");
  const rows = data?.investigations ?? [];
  return (
    <div>
      <PageTitle title="경보 조사"><Refresh onClick={() => void reload()} /></PageTitle>
      <Tabs items={[{ key: "list", label: "조사 기록" }, { key: "stat", label: "원인별 정확도" }]} on={tab} onPick={setTab} />
      <ErrorLine text={error} />
      {rows.length === 0 ? <Empty>{loading ? "불러오는 중..." : "조사 기록이 없습니다."}</Empty> : tab === "list" ? (
        <table className="tbl">
          <thead><tr><th>경보</th><th>유력한 원인</th><th>판정</th><th>시작</th></tr></thead>
          <tbody>{rows.map((v) => (
            <tr key={v.inv_seq} className="click" onClick={() => navigate(`/investigations/${v.inv_seq}`)}>
              <td>{v.title ?? `경보 ${v.alerts}건`}</td><td>{v.top_cause ?? ""}</td><td><Badge name={stateOf(v)} /></td><td className="t">{dt(v.opened_at)}</td>
            </tr>
          ))}</tbody>
        </table>
      ) : (
        <table className="tbl max-w-[720px]">
          <thead><tr><th>원인</th><th className="n">조사</th><th className="n">일치</th><th className="n">불일치</th><th className="n">보류</th></tr></thead>
          <tbody>{data!.verdicts.map((v) => (
            <tr key={v.cause}><td>{v.cause}</td><td className="n">{v.total}</td><td className="n">{v.맞음}</td><td className="n">{v.다름}</td><td className="n">{v.모름}</td></tr>
          ))}</tbody>
        </table>
      )}
    </div>
  );
}

function Detail({ seq }: { seq: number }) {
  const { data: d, error, reload } = useLoad(() => get<InvestigationDetail>(`op/investigations/${seq}`), [seq]);
  const [tab, setTab] = useState<(typeof TABS)[number]["key"]>("summary");
  if (error) return <ErrorLine text={error} />;
  if (!d) return <Empty>불러오는 중...</Empty>;
  const done = d.status === "완료";
  const [head, ...sections] = normalizeSections(d.shown);
  const isCause = (s: Section) => s.title.startsWith("원인 후보"), isTime = (s: Section) => s.title === "시간 순서";
  return (
    <div>
      <PageTitle title={d.title ?? d.alerts[0]?.title ?? `조사 ${d.inv_seq}`} state={<Badge name={stateOf(d)} />} />
      <Info rows={[["발생", dt(d.alerts[0]?.occurred_at ?? d.opened_at)], ["조사 시점 상태", head?.lines[0]?.split(" · ")[2]], ["대상", d.alerts[0]?.asset]]} />
      {d.status === "실패" && <div className="gf-down" role="alert">조사에 실패했습니다. 경보를 직접 확인하십시오.</div>}
      {(d.status === "대기" || d.status === "조사중") && <Empty>에이전트가 조사하고 있습니다.</Empty>}
      {!done ? <Alerts d={d} /> : (
        <div className="split">
          <div className="min-w-0">
            <Tabs items={TABS} on={tab} onPick={setTab} />
            {tab === "summary" && (
              <>
                {sections.filter(isCause).map((s, i) => <Cause key={i} s={s} />)}
                {sections.filter((s) => !isCause(s) && !isTime(s) && !s.model && !s.title.startsWith("[모델 의견]")).map((s, i) => <SectionView key={i} s={s} />)}
              </>
            )}
            {tab === "timeline" && sections.filter(isTime).map((s, i) => <SectionView key={i} s={{ ...s, title: "" }} />)}
            {tab === "evidence" && (
              <>
                {sections.filter((s) => s.model).map((s, i) => <SectionView key={i} s={s} />)}
                <Block title="조사한 경보"><Alerts d={d} /></Block>
                <Block title="수집 자료"><Evidence items={d.evidence} /></Block>
              </>
            )}
          </div>
          <aside><Judge d={d} onDone={reload} /></aside>
        </div>
      )}
    </div>
  );
}

const Alerts = ({ d }: { d: InvestigationDetail }) => (
  <table className="tbl"><tbody>{d.alerts.map((a) => (
    <tr key={a.alert_seq}>
      <td className="w-[60px]"><Badge name={a.severity} /></td>
      <td>{a.title}{a.suspect && <span className="badge badge-bad ml-1">주입 의심</span>}<div className="text-ink-2">{a.detail}</div></td><td className="t n">{dt(a.occurred_at)}</td>
    </tr>
  ))}</tbody></table>
);

/** 가장 유력한 원인과 그 근거. 나머지 후보는 이름만 적는다. */
function Cause({ s }: { s: Section }) {
  const { causes } = splitCauses(s.lines);
  const top = causes[0]?.likelihood !== "낮음" ? causes[0] : undefined;
  const others = causes.filter((c) => c !== top);
  return (
    <Block title={s.title.replace(/^원인 후보:? ?/, "") || "유력한 원인"}>
      {top ? (
        <div className="doc">
          <div className="text-[20px] leading-[28px] text-white">{top.name}</div>
          <ul className="mt-1!">{top.pros.map((t) => <li key={t}>{t}</li>)}</ul>
          {top.cons.length > 0 && <div className="mt-2 text-ink-2">반론: {top.cons.join(" ")}</div>}
        </div>
      ) : <div>유력한 원인을 찾지 못했습니다.</div>}
      {others.length > 0 && <div className="mt-2 text-[13px] text-ink-2">다른 후보: {others.map((c) => c.name).join(", ")}</div>}
    </Block>
  );
}

function Judge({ d, onDone }: { d: InvestigationDetail; onDone: () => Promise<void> }) {
  const { notify } = useDialogs();
  const [note, setNote] = useState(d.verdict_note ?? "");
  const [busy, setBusy] = useState(false);
  async function send(verdict: string) {
    setBusy(true);
    try {
      await post(`op/investigations/${d.inv_seq}/verdict`, { verdict, note });
      notify("판정을 남겼습니다.");
      await onDone();
    } catch (e) { notify(errText(e), "error"); } finally { setBusy(false); }
  }
  return (
    <Block title="원인 판정">
      <label className="fld mb-3"><span>메모</span><textarea className="inp" rows={2} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} /></label>
      <div className="flex gap-2" role="group" aria-label="첫째 원인이 맞았는지">
        {VERDICTS.map((v) => <button key={v} className={`btn flex-1 ${d.verdict === v ? "btn-primary" : ""}`} aria-pressed={d.verdict === v} disabled={busy} onClick={() => void send(v)}>{label(v).replace("원인 ", "")}</button>)}
      </div>
      {d.verdict && <div className="mt-2 text-[12px] text-ink-2">{d.verdict_by}, {dt(d.verdict_at)}</div>}
    </Block>
  );
}
