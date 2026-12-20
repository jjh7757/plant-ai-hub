// H15 경보 조사(IT-OPS): 조사 에이전트가 올린 기록, 조사한 경보, 근거, 사람의 판정(AI 02 9절).
// 원인 후보와 가능성은 에이전트의 규칙이 정한 것이고 확정이 아니다. 맞았는지는 사람이 남기고, 원인별로 세어 규칙을 고칠 근거로 쓴다.
// 화면의 짜임과 값은 설계 29번(Cloudscape 짜임과 값, 어두운 허브 바탕, 범위 클래스 `.cs`): 상태 띠 아래 흰 상자 안에 탭 넷(근거 원인·조사 타임라인·조치 계획·근거 자료).
import { get, post, useDialogs } from "@plant/ui";
import { useEffect, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router";
import type { ActionBoard, DrillBoard, InvestigationDetail, InvestigationRow, VerdictCount } from "../api";
import { normalizeSections, splitCauses, type Section } from "../lib/briefing";
import { causeParagraphs, observations } from "../lib/causeView";
import { brief, dt } from "../lib/format";
import { capacity, personalHosts } from "../lib/actions";
import { hubChecks, lastNature, modelCause, recordLine, stepRows, whole, type StepRow } from "../lib/investigate";
import { planCount } from "../lib/planCount";
import { liveText, type LiveText } from "../lib/live";
import { did, polite } from "../lib/polite";
import { label } from "../lib/status";
import { Evidence, SectionView } from "../parts/Report";
import { Drill } from "../parts/Drill";
import { Band, Count, Expand, Flash, Heading } from "../parts/Cs";
import { Hypotheses, Relations, References, Rejected, Rules, Unknown } from "../parts/Grounds";
import { Respond } from "../parts/Respond";
import { SystemMap, sent } from "../parts/SystemMap";
import { TodoList } from "../parts/Todo";
import { Badge, Block, Empty, ErrorLine, Info, Refresh, Tabs, errText, useLoad } from "../parts/Parts";

const VERDICTS = ["맞음", "다름", "모름"] as const;
const stateOf = (v: { status: string; verdict: string | null }) => (v.status === "완료" ? v.verdict ?? "판정 전" : v.status);
type TabKey = "cause" | "timeline" | "plan" | "evidence";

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
    <div className="cs">
      <div className="cs-head"><div><h1 className="cs-title">경보 조사</h1></div><Refresh onClick={() => { void reload(); void reloadDrill(); }} /></div>
      {drill?.on && <div className="cs-box"><div className="cs-body"><Drill b={drill} reload={reloadDrill} where="list" /></div></div>}
      <div className="cs-box">
        <Tabs items={[{ key: "list", label: "조사 기록" }, { key: "stat", label: "원인별 정확도" }]} on={tab} onPick={setTab} />
        <div className="cs-body">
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
      </div>
    </div>
  );
}

function Detail({ seq }: { seq: number }) {
  const { data: d, error, reload } = useLoad(() => get<InvestigationDetail>(`op/investigations/${seq}`), [seq]);
  const live = d?.status === "대기" || d?.status === "조사중";
  useEffect(() => {  // 조사하는 동안 AI가 찾아본 것을 이어서 읽는다
    if (!live) return;
    const t = setInterval(() => { if (!document.hidden) void reload(); }, 2500);
    return () => clearInterval(t);
  }, [live, reload]);
  if (error) return <div className="cs"><ErrorLine text={error} /></div>;
  if (!d) return <div className="cs"><Empty>불러오는 중...</Empty></div>;
  return <View d={d} reload={reload} live={live} />;
}

const stuck = (c: ReturnType<typeof capacity>) => !!(c?.wait || c?.normal);

function View({ d, reload, live }: { d: InvestigationDetail; reload: () => Promise<void>; live: boolean }) {
  const done = d.status === "완료", waiting = !!d.drill?.live && d.alerts.length === 0;
  const [tab, setTab] = useState<TabKey>("timeline");  // 첫 탭은 구성 그림과 침입 경로가 보이는 조사 타임라인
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
  // 조치 단추와 구성 그림이 같은 장비 상태를 보도록 여기서 한 번 읽는다
  const acts = actsOf(d), url = `op/investigations/${d.inv_seq}/actions`;
  const { data: board, error: boardError, reload: reloadBoard } = useLoad(async () => (done && acts.length ? await get<ActionBoard>(`${url}?auto=1`) : null), [url, acts.length, done]);
  const on = (board?.device.active.length ?? 0) > 0 || acts.some((a) => board && stuck(capacity(a.kind, a.target, board.device)));
  useEffect(() => {  // 걸린 조치가 있으면 남은 시간과 막은 횟수를, 지금은 할 것이 없는 용량 조치가 있으면 다시 할 수 있게 됐는지를 새로 읽는다
    if (!on) return;
    const t = setInterval(() => { if (!document.hidden) void reloadBoard(); }, 15000);
    return () => clearInterval(t);
  }, [on, reloadBoard]);

  const todo = planCount(acts.length, left), planLabel = todo > 0 ? <>조치 계획<Count n={todo} /></> : "조치 계획";
  const tabs: { key: TabKey; label: ReactNode }[] = done
    ? [{ key: "timeline", label: "조사 타임라인" }, { key: "cause", label: "근거 원인" }, { key: "plan", label: planLabel }, { key: "evidence", label: "근거 자료" }]
    : [{ key: "timeline", label: "조사 타임라인" }];
  const at = d.alerts[0]?.occurred_at;
  return (
    <div className="cs">
      <div className="cs-head">
        <div>
          <div className="cs-titlerow">
            <h1 className="cs-title">{d.title ?? d.alerts[0]?.title ?? d.drill?.title ?? `조사 ${d.inv_seq}`}</h1>
          </div>
          <div className="cs-meta">만든 때 {dt(d.opened_at)} · 경보 조사 에이전트가 만듦{at && ` · 경보 발생 ${dt(at)}`}</div>
        </div>
        <button className="btn cs-pill" onClick={() => void reload()}>새로 읽기</button>
      </div>
      {done && <Band tone="success" title="조사를 마쳤습니다">{dt(d.done_at)}</Band>}
      {d.status === "실패" && <Band tone="error" title="조사에 실패했습니다">{d.drill?.live && d.alerts.length === 0 ? `운영 수집기의 경보가 오지 않아 조사를 시작하지 못했습니다. ${liveText(d.drill.case)?.back ?? ""}` : "경보를 직접 확인해 주세요."}</Band>}
      {live && <Band tone="info" title="조사하고 있습니다" live>{waiting ? <Waiting since={d.opened_at} what={liveText(d.drill?.case)} /> : `시작 ${dt(d.opened_at)}${steps.length > 0 ? ` · 기록 ${steps.length}건을 찾아봤습니다.` : ""}`}</Band>}
      <div className="cs-box">
        <Tabs items={tabs} on={tab} onPick={setTab} />
        <div className="cs-body">
          {tab === "cause" && <CauseTab d={d} sections={sections} reload={reload} />}
          {tab === "timeline" && (done ? (
            <Timeline d={d} acts={acts} board={board} steps={steps} times={sections.filter(isTime)} />
          ) : (
            <>
              {d.alerts.length > 0 && <Block title="들어온 경보"><Alerts d={d} /></Block>}
              {steps.length > 0 && <Block title="찾아본 기록"><Steps d={d} rows={steps} /></Block>}
              {d.alerts.length === 0 && steps.length === 0 && <Empty>아직 찾아본 기록이 없습니다.</Empty>}
              <Story d={d} done={false} />
            </>
          ))}
          {tab === "plan" && <Plan d={d} acts={acts} board={board} error={boardError} reload={reloadBoard} url={url} />}
          {tab === "evidence" && (
            <>
              <Origin d={d} />
              <HubChecks d={d} sections={sections} />
              <Target d={d} sections={sections} />
              {(acts.length > 0 || left > 0) && <button className="link cs-more block" onClick={() => setTab("plan")}>조치 계획 보기: {acts.length > 0 ? `바로 실행할 조치 ${acts.length}개` : "바로 실행할 조치 없음"}{left > 0 && `, 직접 할 일 ${left}개`}</button>}
              <Unknown lines={sections.filter(isUnknown).flatMap((x) => x.lines)} />
              <References refs={d.references} removed={d.kb_ids_removed} />
              <Hypotheses d={d} />
              <Relations d={d} />
              <Rejected lines={rejected} />
              {sections.filter(isCause).map((s, i) => <Rules key={i} s={s} rule={found} />)}
              {sections.filter((s) => !isCause(s) && !isTime(s) && !(s.title === "확인 순서" && d.todo.length > 0) && !isModelCause(s) && !isRejected(s) && !isSteps(s) && !isUnknown(s) && !isRefs(s) && !(hasHypo && isHypo(s)) && !(hasRel && isRel(s))).map((s, i) => <SectionView key={i} s={s} />)}
              <Block title="조사한 경보"><Alerts d={d} />{head?.lines[0]?.split(" · ")[2] && <div className="mt-1 text-ink-2">조사 시점 상태: {head.lines[0].split(" · ")[2]}</div>}</Block>
              <Block title="수집 자료"><Evidence items={d.evidence} /></Block>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

/** 문제를 일으킨 뒤 운영 수집기가 경보를 보낼 때까지. ERP를 멈춘 문제는 ERP가 정말 열리지 않는지 바로 눌러 볼 수 있다. */
function Waiting({ since, what }: { since: string; what?: LiveText }) {
  const erp = `${window.location.protocol}//${window.location.host.replace(/^hub\./, "erp.")}/`;
  return (
    <>
      {dt(since)}에 {what?.did ?? "문제를 일으켰습니다"}. 운영 수집기가 알아채고 경보를 보내면 조사를 시작합니다. 보통 {what?.wait ?? "1분"} 안에 시작합니다.
      {what?.open === "erp" && erp.includes("//erp.") && <p><a className="link" href={erp} target="_blank" rel="noreferrer">ERP가 정말 멈췄는지 열어 보기</a></p>}
    </>
  );
}

/** 체험 설명문. AWS 화면에는 없는 군말이라 근거 자료 탭의 기록의 출처(조사 중에는 타임라인 맨 아래)에 작은 글로 둔다. */
function Story({ d, done }: { d: InvestigationDetail; done: boolean }) {
  if (!d.drill?.story) return null;
  return <p className="cs-fine">{d.drill.title} {d.drill.story} {done && <Link className="link" to="/investigations">다른 문제 맡겨 보기</Link>}</p>;
}

/** 근거 원인 탭(AWS 그림과 같은 것만): 원인 한 줄, 설명 문단, 접힌 관찰, 맞았는지 판정. 허브가 가능성을 낮췄거나 확인하지 못한 것만 원인 바로 아래 경고로 둔다. 나머지 허브 확인 결과·조치 대상·모르는 것은 근거 자료 탭에 있다. */
function CauseTab({ d, sections, reload }: { d: InvestigationDetail; sections: Section[]; reload: () => Promise<void> }) {
  const models = sections.filter((s) => s.title === "[모델 의견] 원인").map((s) => ({ s, c: modelCause(s.lines) }));
  const cards = models.flatMap((m) => (m.c ? [m.c] : []));
  const odd = models.filter((m) => !m.c).map((m) => m.s);  // 꼴이 달라 읽지 못한 구역은 글 그대로 보인다
  const rules = sections.filter((s) => /^(원인 후보|규칙 판정)/.test(s.title)).flatMap((s) => splitCauses(s.lines).causes);
  const items = [...d.evidence, ...d.turn_items];
  const count = cards.length > 0 ? cards.length : d.top_cause ? 1 : 0;
  const { warns } = hubChecks(d);
  return (
    <>
      <section className="cs-section">
        <Heading count={count}>근거 원인</Heading>
        {cards.map((c, i) => (
          <div key={i} className="mb-4">
            <h3 className="cs-cause"><span className="no">{i + 1}.</span><span>{polite(c.name)}</span></h3>
            {i === 0 && warns.map((t) => <Flash key={t} tone="warning">{t}</Flash>)}
            {causeParagraphs(c, rules).map((t) => <p key={t} className="cs-text">{t}</p>)}
            <Obs obs={observations(c, items)} />
          </div>
        ))}
        {cards.length === 0 && (d.top_cause ? (
          <div className="mb-4">
            <h3 className="cs-cause"><span className="no">1.</span><span>{polite(whole(d.top_cause))}</span></h3>
            {warns.map((t) => <Flash key={t} tone="warning">{t}</Flash>)}
            {causeParagraphs(null, rules).map((t) => <p key={t} className="cs-text">{t}</p>)}
          </div>
        ) : <p className="cs-sub">유력한 원인을 찾지 못했습니다.</p>)}
        {odd.map((s, i) => <SectionView key={i} s={s} />)}
      </section>
      <section className="cs-section"><Judge d={d} onDone={reload} /></section>
    </>
  );
}

/** 근거 자료 탭 맨 위. 이 기록이 어떤 것인지(체험·실제 장애·옮겨 실음)와 판정 상태를 한 줄로, 이어서 출처 설명과 체험 설명문. */
function Origin({ d }: { d: InvestigationDetail }) {
  const a = d.archive, dr = d.drill;
  const [story, score] = (a?.note ?? "").split(/\.? 채점: /);
  const kind = a ? "이 서버에서 조사하지 않고 옮겨 실은 기록입니다" : dr ? (dr.live ? "이 서버에서 실제로 일으킨 장애의 조사입니다" : "조사 체험입니다") : "이 서버가 받은 경보를 조사한 기록입니다";
  return (
    <Block title="기록의 출처">
      <p className="m-0">{kind}. 판정 상태는 {stateOf(d)}입니다.</p>
      {a && (
        <dl className="pairs wide mt-2" role="note">
          <div><dt>조사한 시각</dt><dd>{dt(a.captured_at)}</dd></div>
          <div><dt>조사한 곳</dt><dd>{a.source.replace("(으)로", "로")}입니다. 이 서버에서 조사하지 않고 옮겨 실었습니다.</dd></div>
          {story && <div><dt>사례</dt><dd>{story}</dd></div>}
          {score && <div><dt>채점 결과</dt><dd>{score}</dd></div>}
        </dl>
      )}
      {dr?.live && <p className="mt-2 mb-0">{liveText(dr.case)?.origin ?? "이 서버에서 실제로 일으킨 장애입니다."} 경보와 기록은 모두 운영 수집기가 보낸 것이고, 저장해 둔 자료는 쓰지 않았습니다. 앞서 한 다른 체험의 경보와 기록은 이 조사에 넣지 않았습니다.</p>}
      {dr && !dr.live && <p className="mt-2 mb-0">실습용 서버에서 {dt(dr.captured_at)}에 실제로 벌인 일의 기록입니다. 시각만 지금으로 옮겼고, 조사는 이 서버에서 새로 했습니다.</p>}
      <Story d={d} done />
    </Block>
  );
}

/** 허브 확인 결과 중 경고가 아닌 것(정보)과 허브가 결론에서 근거를 지웠다는 안내. 경고는 근거 원인 탭에 있다. */
function HubChecks({ d, sections }: { d: InvestigationDetail; sections: Section[] }) {
  const { infos } = hubChecks(d);
  const notes = sections.filter((s) => s.title === "[모델 의견] 원인").flatMap((s) => modelCause(s.lines)?.notes ?? []);
  if (infos.length === 0 && notes.length === 0) return null;
  return (
    <Block title="허브 확인 결과">
      {infos.map((t) => <Flash key={t} tone="info">{t}</Flash>)}
      {notes.map((t) => <p key={t} className="cs-sub">{polite(t)}</p>)}
    </Block>
  );
}

/** 조치할 대상과 모델 결론의 가능성·성격. 근거 원인 탭에서 뺀 정보라 평범한 글로 적는다. */
function Target({ d, sections }: { d: InvestigationDetail; sections: Section[] }) {
  const cards = sections.filter((s) => s.title === "[모델 의견] 원인").flatMap((s) => modelCause(s.lines) ?? []);
  if (cards.length === 0) return null;
  const nature = lastNature(d.turns ?? []);
  return (
    <Block title="조치할 대상">
      {cards.map((c, i) => (
        <p key={i} className="m-0">{i + 1}. {polite(c.name)} {c.target ? `조치할 대상은 ${c.target}입니다.` : "조치할 대상은 정해지지 않았습니다."} 가능성: {c.likelihood}{i === 0 && nature && nature !== "모름" ? `, 성격: ${nature}` : ""}</p>
      ))}
    </Block>
  );
}

/** `관찰 (n)`: 그 원인이 인용한 근거 기록. 접어 두고 펼치면 시각과 한 줄이 보인다. */
function Obs({ obs }: { obs: ReturnType<typeof observations> }) {
  if (obs.length === 0) return null;
  return (
    <Expand title="관찰" count={obs.length}>
      <table className="tbl"><thead><tr><th>시각</th><th>내용</th></tr></thead>
        <tbody>{obs.map((o) => <tr key={o.key}><td className="font-mono whitespace-nowrap">{o.at}</td><td>{o.text}</td></tr>)}</tbody>
      </table>
    </Expand>
  );
}

/** 조사 타임라인 탭: 구성 그림과 지나간 길, 그 아래 시간 순서와 조사 과정을 접고 펴는 칸으로. */
function Timeline({ d, acts, board, steps, times }: { d: InvestigationDetail; acts: ReturnType<typeof actsOf>; board: ActionBoard | null; steps: StepRow[]; times: Section[] }) {
  const mapped = d.path.hops.length > 0 || d.path.marks.length > 0;
  return (
    <>
      {mapped && (
        <div className="cs-inner incident mb-4">
          <SystemMap p={d.path} acts={acts} board={board} />
          <div className="min-w-0">
            {d.path.hops.length > 0 && (
              <ol className="hops">{d.path.hops.map((h, i) => (
                <li key={i}><i aria-hidden="true" className={sent(h) ? "sent" : ""}>{i + 1}</i><span className="font-mono">{h.at.slice(11, 19)}</span><span>{h.state === "추정" && <span className="badge mr-1">추정</span>}{h.text}</span></li>
              ))}</ol>
            )}
          </div>
        </div>
      )}
      {times.map((s, i) => <Expand key={i} title="시간 순서" open><SectionView s={{ ...s, title: "" }} /></Expand>)}
      {steps.length > 0 && <Expand title="조사 과정" count={steps.length}><Steps d={d} rows={steps} /></Expand>}
      {!mapped && times.length === 0 && steps.length === 0 && <Empty>보여 줄 조사 기록이 없습니다.</Empty>}
    </>
  );
}
const actsOf = (d: InvestigationDetail) => d.todo.flatMap((x) => x.acts.map((a) => ({ ...a, notes: x.notes })));

/** 조치 계획 탭: 1단계 바로 실행(허브가 실행하는 조치), 2단계 직접 확인(사람이 할 일). */
function Plan({ d, acts, board, error, reload, url }: { d: InvestigationDetail; acts: ReturnType<typeof actsOf>; board: ActionBoard | null; error: string; reload: () => Promise<void>; url: string }) {
  return (
    <>
      <section className="cs-section">
        <Heading hint="고른 조치를 허브가 실행하고, 결과를 그 조치 아래에 적습니다. 참고와 위험은 조치 서버가 실제로 하는 일을 적은 고정 문장입니다.">1단계: 바로 실행</Heading>
        {acts.length > 0 ? <Respond acts={acts} personal={personalHosts(d.path)} url={url} board={board} error={error} reload={reload} /> : <p className="cs-sub">바로 실행할 조치는 없습니다.</p>}
      </section>
      <section className="cs-section">
        <Heading hint="사람이 직접 해야 하는 일입니다.">2단계: 직접 확인</Heading>
        <TodoList d={d} />
      </section>
      {d.drill?.live && (board?.log.length ?? 0) > 0 && <p className="cs-sub"><Link className="link" to="/monitor">모니터링에서 정상으로 돌아왔는지 보기</Link></p>}
    </>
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
    <Block title="이 원인이 맞았나요?">
      <input className="inp cs-note-inp" aria-label="메모" placeholder="메모" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
      <div className="cs-judge" role="group" aria-label="첫째 원인이 맞았는지">
        {VERDICTS.map((v) => <button key={v} className={`cs-vbtn ${d.verdict === v ? "on" : ""}`} aria-pressed={d.verdict === v} disabled={busy} onClick={() => void send(v)}>{label(v).replace("원인 ", "")}</button>)}
      </div>
      {d.verdict && <div className="mt-2 text-[12px] text-ink-2">{d.verdict_by}, {dt(d.verdict_at)}</div>}
    </Block>
  );
}
