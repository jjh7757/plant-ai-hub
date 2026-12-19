// H15 경보 조사(IT-OPS): 조사 에이전트가 올린 기록, 조사한 경보, 근거, 사람의 판정(AI 02 9절).
// 원인 후보와 가능성은 에이전트의 규칙이 정한 것이고 확정이 아니다. 맞았는지는 사람이 남기고, 원인별로 세어 규칙을 고칠 근거로 쓴다.
import { get, post, useDialogs } from "@plant/ui";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import type { ActionBoard, DrillBoard, InvestigationDetail, InvestigationRow, ProgramCheck, VerdictCount, WorkClaim } from "../api";
import { normalizeSections, type Section } from "../lib/briefing";
import { brief, dt } from "../lib/format";
import { capacity, personalHosts } from "../lib/actions";
import { causeNote, lastNature, modelCause, programNote, recordLine, stepRows, whole, type StepRow } from "../lib/investigate";
import { liveText, type LiveText } from "../lib/live";
import { did, polite } from "../lib/polite";
import { label } from "../lib/status";
import { Evidence, SectionView } from "../parts/Report";
import { Drill } from "../parts/Drill";
import { Hypotheses, ModelCause, Relations, References, Rejected, Rules, Unknown } from "../parts/Grounds";
import { Respond } from "../parts/Respond";
import { SystemMap, sent } from "../parts/SystemMap";
import { TodoList } from "../parts/Todo";
import { Badge, Block, Empty, ErrorLine, Info, PageTitle, Refresh, Tabs, errText, useLoad } from "../parts/Parts";

const LIKELY: Record<string, string> = { 높음: "가능성이 높습니다", 있음: "가능성이 있습니다", 낮음: "가능성이 낮습니다" };
const VERDICTS = ["맞음", "다름", "모름"] as const;
const stateOf = (v: { status: string; verdict: string | null }) => (v.status === "완료" ? v.verdict ?? "판정 전" : v.status);
const TABS = [{ key: "summary", label: "요약" }, { key: "todo", label: "직접 할 일" }, { key: "steps", label: "조사 과정" }, { key: "timeline", label: "시간 순서" }, { key: "evidence", label: "근거 자료" }] as const;

export default function Investigations() {
  const { seq } = useParams();
  return seq ? <Detail key={seq} seq={Number(seq)} /> : <List />;
}

function List() {
  const navigate = useNavigate();
  const { data, error, loading, reload } = useLoad(() => get<{ investigations: InvestigationRow[]; verdicts: VerdictCount[] }>("op/investigations"), []);
  const { data: drill, reload: reloadDrill } = useLoad(() => get<DrillBoard>("op/drills"), []);
  const [tab, setTab] = useState<"list" | "stat">("list");
  const running = drill?.on ? drill.running : null;
  useEffect(() => {  // 맡긴 조사가 끝나면 목록과 단추를 다시 읽는다
    if (running == null) return;
    const t = setInterval(() => { if (!document.hidden) { void reload(); void reloadDrill(); } }, 5000);
    return () => clearInterval(t);
  }, [running, reload, reloadDrill]);
  const rows = data?.investigations ?? [];
  return (
    <div>
      <PageTitle title="경보 조사"><Refresh onClick={() => { void reload(); void reloadDrill(); }} /></PageTitle>
      {drill?.on && <Drill b={drill} reload={reloadDrill} />}
      <Tabs items={[{ key: "list", label: "조사 기록" }, { key: "stat", label: "원인별 정확도" }]} on={tab} onPick={setTab} />
      <ErrorLine text={error} />
      {rows.length === 0 ? <Empty>{loading ? "불러오는 중..." : "조사 기록이 없습니다."}</Empty> : tab === "list" ? (
        <table className="tbl">
          <thead><tr><th>경보</th><th>유력한 원인</th><th>판정</th><th>시작</th></tr></thead>
          <tbody>{rows.map((v) => (
            <tr key={v.inv_seq} className="click" onClick={() => navigate(`/investigations/${v.inv_seq}`)}>
              <td>{v.title ?? `경보 ${v.alerts}건`}{v.archive && <span className="badge ml-2">옮겨 실은 기록</span>}{v.drill && <span className="badge ml-2">조사 체험</span>}</td><td>{v.cause_text ? polite(whole(v.cause_text)) : ""}</td><td><Badge name={stateOf(v)} /></td><td className="t">{dt(v.opened_at)}</td>
            </tr>
          ))}</tbody>
        </table>
      ) : (
        <table className="tbl max-w-[720px]">
          <thead><tr><th>원인</th><th className="n">조사</th><th className="n">일치</th><th className="n">불일치</th><th className="n">보류</th></tr></thead>
          <tbody>{data!.verdicts.map((v) => (
            <tr key={v.cause}><td>{polite(whole(v.cause))}</td><td className="n">{v.total}</td><td className="n">{v.맞음}</td><td className="n">{v.다름}</td><td className="n">{v.모름}</td></tr>
          ))}</tbody>
        </table>
      )}
    </div>
  );
}

function Detail({ seq }: { seq: number }) {
  const { data: d, error, reload } = useLoad(() => get<InvestigationDetail>(`op/investigations/${seq}`), [seq]);
  const [tab, setTab] = useState<(typeof TABS)[number]["key"]>("summary");
  const live = d?.status === "대기" || d?.status === "조사중";
  useEffect(() => {  // 조사하는 동안 AI가 찾아본 것을 이어서 읽는다
    if (!live) return;
    const t = setInterval(() => { if (!document.hidden) void reload(); }, 2500);
    return () => clearInterval(t);
  }, [live, reload]);
  if (error) return <ErrorLine text={error} />;
  if (!d) return <Empty>불러오는 중...</Empty>;
  const done = d.status === "완료", waiting = !!d.drill?.live && d.alerts.length === 0;
  const [head, ...sections] = normalizeSections(d.shown);
  const isCause = (s: Section) => /^(원인 후보|규칙 판정)/.test(s.title), isTime = (s: Section) => s.title === "시간 순서";
  const is = (name: string) => (s: Section) => s.title === `[모델 의견] ${name}`;
  const isModelCause = is("원인"), isRejected = is("버린 가설"), isSteps = is("조사 과정"), isUnknown = (s: Section) => s.title === "추가 확인 필요", isRefs = is("참고한 자료"), isHypo = is("가설과 확인"), isRel = is("앞 경보와의 관계");  // 본문의 참고한 자료 구역은 메일용이다. 화면은 허브가 저장한 값(`references`)으로 그린다
  const steps = stepRows(d.turns ?? []);
  const found = sections.some(isModelCause);
  const hasRel = (d.relations?.length ?? 0) > 0;  // 앞 경보와의 관계 구역도 허브가 저장한 값(`relations`)으로 그린다
  const hasHypo = (d.hypotheses?.length ?? 0) > 0;  // 가설과 확인 구역은 허브가 저장한 값으로 그린다. 그 구역 끝의 "버린 가설" 줄은 아래 아닌 원인 표로 간다
  const rejected = [...sections.filter(isRejected).flatMap((s) => s.lines), ...(hasHypo ? sections.filter(isHypo).flatMap((s) => s.lines).filter((l) => l.startsWith("· 버린 가설: ")).map((l) => "· " + l.slice("· 버린 가설: ".length)) : [])];
  const left = d.todo.filter((x) => x.kind !== "조회" && x.acts.length === 0).length;
  return (
    <div>
      <PageTitle title={d.title ?? d.alerts[0]?.title ?? d.drill?.title ?? `조사 ${d.inv_seq}`}
        state={<><Badge name={stateOf(d)} /><span className="text-ink-2">{dt(d.alerts[0]?.occurred_at ?? d.opened_at)} 발생</span>{d.archive && <span className="badge" title={d.archive.source}>옮겨 실은 기록</span>}{d.drill && (d.drill.live ? <span className="badge badge-bad">실제 장애</span> : <span className="badge">조사 체험</span>)}</>} />
      {d.status === "실패" && <div className="gf-down" role="alert">{d.drill?.live && d.alerts.length === 0 ? `운영 수집기의 경보가 오지 않아 조사를 시작하지 못했습니다. ${liveText(d.drill.case)?.back ?? ""}` : "조사에 실패했습니다. 경보를 직접 확인해 주세요."}</div>}
      {d.drill?.story && <p className="m-0 mb-4 max-w-[900px] ">{d.drill.title} {d.drill.story} <span className="text-ink-2">(이 설명은 AI에게 주지 않았습니다.)</span> {done && <Link className="link" to="/investigations">다른 문제 맡겨 보기</Link>}</p>}
      {live && waiting && <Waiting since={d.opened_at} what={liveText(d.drill?.case)} />}
      {live && !waiting && <div className="mb-4" role="status"><span className="live" aria-hidden="true" />{steps.length > 0 ? `AI가 기록 ${steps.length}건을 찾아봤고, 이어서 조사하고 있습니다.` : "AI가 경보를 받아 조사를 시작했습니다."}</div>}
      {!done ? <>{d.alerts.length > 0 && <Block title="들어온 경보"><Alerts d={d} /></Block>}{steps.length > 0 && <Block title="AI가 찾아본 기록"><Steps d={d} rows={steps} /></Block>}</> : (
        <>
          <Tabs items={TABS.filter((t) => t.key !== "steps" || steps.length > 0).map((t) => (t.key === "todo" && left > 0 ? { ...t, label: `${t.label} ${left}` } : t))} on={tab} onPick={setTab} />
          {tab === "summary" && <Summary d={d} cause={sections.filter(isModelCause).map((s) => modelCause(s.lines))[0] ?? null} onMore={() => setTab("todo")} left={left} />}
          {tab === "todo" && <div className="split"><div className="min-w-0"><TodoList d={d} /></div><aside><Judge d={d} onDone={reload} /></aside></div>}
          {tab === "steps" && <Steps d={d} rows={steps} />}
          {tab === "timeline" && sections.filter(isTime).map((s, i) => <SectionView key={i} s={{ ...s, title: "" }} />)}
          {tab === "evidence" && (
            <>
              {d.archive && <Origin a={d.archive} />}
              {d.drill?.live && <Block title="기록의 출처"><p className="m-0">{liveText(d.drill.case)?.origin ?? "이 서버에서 실제로 일으킨 장애입니다."} 경보와 기록은 모두 운영 수집기가 보낸 것이고, 저장해 둔 자료는 쓰지 않았습니다. 앞서 한 다른 체험의 경보와 기록은 이 조사에 넣지 않았습니다.</p></Block>}
              {d.drill && !d.drill.live && <Block title="기록의 출처"><p className="m-0">실습용 서버에서 {dt(d.drill.captured_at)}에 실제로 벌인 일의 기록입니다. 시각만 지금으로 옮겼고, 조사는 이 서버에서 새로 했습니다.</p></Block>}
              <WorkCheck c={d.work_claim} />
              <ProgramCheckView c={d.program_check} />
              {sections.filter(isModelCause).map((s, i) => <ModelCause key={i} s={s} items={d.evidence} />)}
              <References refs={d.references} removed={d.kb_ids_removed} />
              <Hypotheses d={d} />
              <Relations d={d} />
              <Rejected lines={rejected} />
              {sections.filter(isCause).map((s, i) => <Rules key={i} s={s} rule={found} />)}
              <Unknown lines={sections.filter(isUnknown).flatMap((s) => s.lines)} />
              {sections.filter((s) => !isCause(s) && !isTime(s) && !(s.title === "확인 순서" && d.todo.length > 0) && !isModelCause(s) && !isRejected(s) && !isSteps(s) && !isUnknown(s) && !isRefs(s) && !(hasHypo && isHypo(s)) && !(hasRel && isRel(s))).map((s, i) => <SectionView key={i} s={s} />)}
              <Block title="조사한 경보"><Alerts d={d} />{head?.lines[0]?.split(" · ")[2] && <div className="mt-1 text-ink-2">조사 시점 상태: {head.lines[0].split(" · ")[2]}</div>}</Block>
              <Block title="수집 자료"><Evidence items={d.evidence} /></Block>
            </>
          )}
        </>
      )}
    </div>
  );
}

/** 문제를 일으킨 뒤 운영 수집기가 경보를 보낼 때까지. ERP를 멈춘 문제는 ERP가 정말 열리지 않는지 바로 눌러 볼 수 있다. */
function Waiting({ since, what }: { since: string; what?: LiveText }) {
  const erp = `${window.location.protocol}//${window.location.host.replace(/^hub\./, "erp.")}/`;
  return (
    <div className="mb-4" role="status">
      <p className="m-0 mb-2"><span className="live" aria-hidden="true" />{dt(since)}에 {what?.did ?? "문제를 일으켰습니다"}. 운영 수집기가 알아채고 경보를 보내면 AI가 조사를 시작합니다. 보통 {what?.wait ?? "1분"} 안에 시작합니다.</p>
      {what?.open === "erp" && erp.includes("//erp.") && <a className="link" href={erp} target="_blank" rel="noreferrer">ERP가 정말 멈췄는지 열어 보기</a>}
    </div>
  );
}

const stuck = (c: ReturnType<typeof capacity>) => !!(c?.wait || c?.normal);

/** 첫 쪽: 구성 그림에 이상이 난 곳과 지나간 길, 그 옆에 바로 실행할 조치. 설명과 근거는 다른 탭에 있다. */
function Summary({ d, cause, left, onMore }: { d: InvestigationDetail; cause: ReturnType<typeof modelCause>; left: number; onMore: () => void }) {
  const acts = d.todo.flatMap((x) => x.acts.map((a) => ({ ...a, notes: x.notes }))), url = `op/investigations/${d.inv_seq}/actions`;
  const { data: board, error, reload } = useLoad(async () => (acts.length ? await get<ActionBoard>(`${url}?auto=1`) : null), [url, acts.length]);
  const on = (board?.device.active.length ?? 0) > 0 || acts.some((a) => board && stuck(capacity(a.kind, a.target, board.device)));
  useEffect(() => {  // 걸린 조치가 있으면 남은 시간과 막은 횟수를, 지금은 할 것이 없는 용량 조치가 있으면 다시 할 수 있게 됐는지를 새로 읽는다
    if (!on) return;
    const t = setInterval(() => { if (!document.hidden) void reload(); }, 15000);
    return () => clearInterval(t);
  }, [on, reload]);
  return (
    <>
      <p className="cause">{cause ? <>{polite(cause.name)}<span className="badge ml-2">{causeNote(LIKELY[cause.likelihood] ?? cause.likelihood, lastNature(d.turns ?? []))}</span></> : (d.top_cause ? polite(whole(d.top_cause)) : "유력한 원인을 찾지 못했습니다.")}</p>
      <WorkCheck c={d.work_claim} />
      <ProgramCheckView c={d.program_check} />
      <div className="incident">
        {(d.path.hops.length > 0 || d.path.marks.length > 0) && <SystemMap p={d.path} acts={acts} board={board} />}
        <div className="min-w-0">
          {d.path.hops.length > 0 && (
            <ol className="hops">{d.path.hops.map((h, i) => (
              <li key={i}><i aria-hidden="true" className={sent(h) ? "sent" : ""}>{i + 1}</i><span className="font-mono">{h.at.slice(11, 19)}</span><span>{h.state === "추정" && <span className="badge mr-1">추정</span>}{h.text}</span></li>
            ))}</ol>
          )}
          {acts.length > 0 && <Respond acts={acts} personal={personalHosts(d.path)} url={url} board={board} error={error} reload={reload} />}
          {left > 0 && <button className="link text-[13px]" onClick={onMore}>{acts.length > 0 ? "" : "바로 실행할 조치는 없습니다. "}직접 할 일 {left}개 보기</button>}
        </div>
      </div>
    </>
  );
}

/** 승인된 작업이라는 결론을 허브가 목록과 맞춘 결과(AI 17). 글은 허브가 쓴 것이고 에이전트가 올린 글이 아니다. 확인되지 않았으면 경고로 보인다. */
function WorkCheck({ c }: { c: WorkClaim | null | undefined }) {
  if (!c) return null;
  if (c.state === "확인") return <p className="m-0 mb-4 max-w-[900px]" role="note">{c.message}</p>;
  return <div className="gf-down mb-4 max-w-[900px]" role="alert">{c.message}</div>;
}

/** 사고 서버의 프로세스를 시스템 구성과 견준 결과(AI 18). 글은 허브가 쓴 것이다. 허브가 가능성을 낮췄으면 까닭을 경고로 먼저 보인다. */
function ProgramCheckView({ c }: { c: ProgramCheck | null | undefined }) {
  const n = programNote(c);
  if (!n) return null;
  return (
    <div className="mb-4 max-w-[900px]">
      {n.alert && <div className="gf-down mb-2" role="alert">{n.alert}</div>}
      {n.lines.length > 0 && <p className="m-0" role="note">허브가 시스템 구성과 견준 결과입니다. {n.lines.join(" ")}</p>}
    </div>
  );
}

/** 옮겨 실은 기록의 출처. 이 서버에서 조사한 것이 아니라는 것을 늘 적는다. */
function Origin({ a }: { a: NonNullable<InvestigationDetail["archive"]> }) {
  const [story, score] = (a.note ?? "").split(/\.? 채점: /);
  return (
    <Block title="기록의 출처">
      <dl className="pairs wide" role="note">
        <div><dt>조사한 시각</dt><dd>{dt(a.captured_at)}</dd></div>
        <div><dt>조사한 곳</dt><dd>{a.source.replace("(으)로", "로")}입니다. 이 서버에서 조사하지 않고 옮겨 실었습니다.</dd></div>
        {story && <div><dt>사례</dt><dd>{story}</dd></div>}
        {score && <div><dt>채점 결과</dt><dd>{score}</dd></div>}
      </dl>
    </Block>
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
        <thead><tr><th className="n">차례</th><th>확인한 내용</th><th>조회한 기록</th><th className="n">결과</th></tr></thead>
        <tbody>{rows.map((r, i) => {
          const seen = r.refs.flatMap((x) => items.get(x) ?? []);
          const toggle = () => setOpen(open === i ? null : i);
          return [
            <tr key={i} className={seen.length ? "click" : undefined} aria-expanded={seen.length ? open === i : undefined} onClick={seen.length ? toggle : undefined}>
              <td className="n">{i > 0 && rows[i - 1]!.turn === r.turn ? "" : r.turn}</td><td>{did(r.why)}</td>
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
