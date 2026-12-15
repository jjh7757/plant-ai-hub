// H15 경보 조사(IT-OPS): 조사 에이전트가 올린 기록, 조사한 경보, 근거, 사람의 판정(AI 02 9절).
// 원인 후보와 가능성은 에이전트의 규칙이 정한 것이고 확정이 아니다. 맞았는지는 사람이 남기고, 원인별로 세어 규칙을 고칠 근거로 쓴다.
import { get, post, useDialogs } from "@plant/ui";
import { useState } from "react";
import { useNavigate, useParams } from "react-router";
import type { InvestigationDetail, InvestigationRow, VerdictCount } from "../api";
import { normalizeSections, splitCauses, type Section } from "../lib/briefing";
import { brief, dt } from "../lib/format";
import { modelCause, recordLine, stepRows, type StepRow } from "../lib/investigate";
import { label } from "../lib/status";
import { Evidence, SectionView } from "../parts/Report";
import { Badge, Block, Empty, ErrorLine, Info, PageTitle, Refresh, Tabs, errText, useLoad } from "../parts/Parts";

const VERDICTS = ["맞음", "다름", "모름"] as const;
const stateOf = (v: { status: string; verdict: string | null }) => (v.status === "완료" ? v.verdict ?? "판정 전" : v.status);
const TABS = [{ key: "summary", label: "요약" }, { key: "steps", label: "조사 과정" }, { key: "timeline", label: "시간 순서" }, { key: "evidence", label: "근거 자료" }] as const;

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
              <td>{v.title ?? `경보 ${v.alerts}건`}{v.archive && <span className="badge ml-2">옮겨 실은 기록</span>}</td><td>{v.top_cause ?? ""}</td><td><Badge name={stateOf(v)} /></td><td className="t">{dt(v.opened_at)}</td>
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
  const isCause = (s: Section) => /^(원인 후보|규칙 판정)/.test(s.title), isTime = (s: Section) => s.title === "시간 순서";
  const is = (name: string) => (s: Section) => s.title === `[모델 의견] ${name}`;
  const isModelCause = is("원인"), isRejected = is("버린 가설"), isSteps = is("조사 과정");
  const steps = stepRows(d.turns ?? []);
  const found = sections.some(isModelCause);
  return (
    <div>
      <PageTitle title={d.title ?? d.alerts[0]?.title ?? `조사 ${d.inv_seq}`} state={<Badge name={stateOf(d)} />} />
      {d.archive && (
        <Block className="mb-3"><div role="note">
          이 기록은 {dt(d.archive.captured_at)}에 {d.archive.source}입니다. 이 서버에서 조사한 것이 아니라 옮겨 실은 것입니다.
          {d.archive.note && <div className="mt-1 text-ink-2">{d.archive.note}</div>}
        </div></Block>
      )}
      <Info rows={[["발생", dt(d.alerts[0]?.occurred_at ?? d.opened_at)], ["조사 시점 상태", head?.lines[0]?.split(" · ")[2]], ["대상", d.alerts[0]?.asset]]} />
      {d.status === "실패" && <div className="gf-down" role="alert">조사에 실패했습니다. 경보를 직접 확인하십시오.</div>}
      {(d.status === "대기" || d.status === "조사중") && <Empty>에이전트가 조사하고 있습니다.</Empty>}
      {!done ? <Alerts d={d} /> : (
        <div className="split">
          <div className="min-w-0">
            <Tabs items={TABS.filter((t) => t.key !== "steps" || steps.length > 0)} on={tab} onPick={setTab} />
            {tab === "summary" && (
              <>
                {sections.filter(isModelCause).map((s, i) => <ModelCause key={i} s={s} />)}
                {sections.filter(isRejected).map((s, i) => <SectionView key={i} s={s} />)}
                {sections.filter(isCause).map((s, i) => <Cause key={i} s={s} rule={found} />)}
                {sections.filter((s) => !isCause(s) && !isTime(s) && !s.model && !s.title.startsWith("[모델 의견]")).map((s, i) => <SectionView key={i} s={s} />)}
              </>
            )}
            {tab === "steps" && <Steps d={d} rows={steps} />}
            {tab === "timeline" && sections.filter(isTime).map((s, i) => <SectionView key={i} s={{ ...s, title: "" }} />)}
            {tab === "evidence" && (
              <>
                {sections.filter((s) => s.model && !isModelCause(s) && !isRejected(s) && !isSteps(s)).map((s, i) => <SectionView key={i} s={s} />)}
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

/** 단계별 조사의 결론과 근거(모델 의견). */
function ModelCause({ s }: { s: Section }) {
  const c = modelCause(s.lines);
  if (!c) return <SectionView s={s} />;
  return (
    <Block title={<>유력한 원인<span className="badge ml-2 font-normal">모델 의견</span></>}>
      <div className="doc">
        <div className="text-[20px] leading-[28px] text-white">{c.name}</div>
        <div className="mt-1 text-ink-2">가능성 {c.likelihood}{c.target && `, 대상 ${c.target}`}</div>
        {c.text.map((t) => <p key={t} className="mt-2">{t}</p>)}
        {c.proofs.length > 0 && <ul className="mt-2!">{c.proofs.map((p, i) => <li key={i} title={p.ref}>{p.text}</li>)}</ul>}
        {c.notes.map((t) => <div key={t} className="mt-2 text-ink-2">{t}</div>)}
      </div>
    </Block>
  );
}

/** 모델이 고른 조회를 차례대로. 줄을 누르면 그때 본 기록이 펼쳐진다. */
function Steps({ d, rows }: { d: InvestigationDetail; rows: StepRow[] }) {
  const [open, setOpen] = useState<number | null>(null);
  const items = new Map(d.turn_items.map((e) => [e.ref, e]));
  const last = d.turns[d.turns.length - 1];
  const tokens = d.turns.reduce((n, t) => n + t.usage.input_tokens + t.usage.output_tokens, 0);
  return (
    <>
      <Info rows={[["모델", last?.model], ["모델 호출", `${d.turns.length}회`], ["조회", `${rows.length}건`], ["토큰", tokens.toLocaleString()]]} />
      <table className="tbl">
        <thead><tr><th className="n">차례</th><th>확인한 이유</th><th>조회</th><th className="n">결과</th></tr></thead>
        <tbody>{rows.map((r, i) => {
          const seen = r.refs.flatMap((x) => items.get(x) ?? []);
          const toggle = () => setOpen(open === i ? null : i);
          return [
            <tr key={i} className={seen.length ? "click" : undefined} aria-expanded={seen.length ? open === i : undefined} onClick={seen.length ? toggle : undefined}>
              <td className="n">{i > 0 && rows[i - 1]!.turn === r.turn ? "" : r.turn}</td><td>{r.why}</td>
              <td>{r.tool}{r.cond && <div className="text-[12px] text-ink-2">{r.cond}</div>}</td>
              <td className={`n whitespace-nowrap ${r.bad ? "text-danger" : ""}`}>{r.result}</td>
            </tr>,
            open === i && (
              <tr key={`${i}-open`}><td /><td colSpan={3} className="text-[12px] break-all text-ink-2">
                {seen.map((e) => {
                  const line = e.available ? recordLine(e.tool_cd ?? "", e.value) : null;
                  return (
                    <div key={e.ref} title={e.ref}>
                      {line && <span className="mr-2 font-mono">{line.at}</span>}{e.suspect && <span className="badge badge-bad mr-1">주입 의심</span>}
                      {line ? line.text : e.available && e.value != null ? brief(e.value) : "보관 기간이 지났습니다."}
                    </div>
                  );
                })}
              </td></tr>
            ),
          ];
        })}</tbody>
      </table>
    </>
  );
}

/** 가장 유력한 원인과 그 근거. 나머지 후보는 이름만 적는다. 단계별 조사의 결론이 있으면(`rule`) 규칙이 낸 답으로 따로 적는다. */
function Cause({ s, rule }: { s: Section; rule: boolean }) {
  const { causes } = splitCauses(s.lines);
  const top = causes[0]?.likelihood !== "낮음" ? causes[0] : undefined;
  const others = causes.filter((c) => c !== top);
  return (
    <Block title={s.title.replace(/^(원인 후보|규칙 판정):? ?/, "") || (rule ? "규칙 판정" : "유력한 원인")}>
      {top ? (
        <div className="doc">
          <div className={rule ? "text-white" : "text-[20px] leading-[28px] text-white"}>{top.name}</div>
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
