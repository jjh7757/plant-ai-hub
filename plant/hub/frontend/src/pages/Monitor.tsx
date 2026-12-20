// H14 모니터링(IT-OPS): 숫자, 시간대별 상태, 시계열, 진행 중인 이상, 최근 변화, 점검 목록(02 4.6절). `GET /api/v1/op/monitor` 하나로 받는다.
// 평소에는 1분마다, 조사 체험이 돌거나 체험 띠가 남아 있으면 5초마다 스스로 갱신한다(AI 02 9.9.1절). 이 갱신(auto=1)은 로그인 시간을 늘리지 않고, 화면이 가려져 있으면 쉰다.
// 탭과 판 아래에 조사 체험 구역이 있다(체험이 켜졌을 때만, 단계 띠는 맨 위): 사고를 일으키면 운영 수집기가 경보를 내고 경보 조사 에이전트가 조사하는 한 바퀴를 이 화면에서 본다.
// 제목에는 밖에서 온 글이 섞일 수 있다: 글로만 그리고 주입 의심 표시를 붙인다(01 4.4절).
import { get } from "@plant/ui";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";
import type { DrillBoard, InvestigationDetail, MonitorData, MonitorSecurity } from "../api";
import { KEY, markEnded, readStored, refreshLabel, refreshMs, secondsSince, stageOf, stageText, startStored, ENDED, type Mine, type Stored } from "../lib/drillFlow";
import { brief, dt } from "../lib/format";
import { liveText } from "../lib/live";
import { addSeries, elapsed, RANGES, STALE, type Point } from "../lib/monitor";
import { CHART_OF, hasSecurityLoose, LINK_TEXT, recentText, rowLevel, tabAfterStart } from "../lib/security";
import { boxView, checksOf, footnote, looseBad } from "../lib/sysmap";
import { ConfigMap } from "../parts/ConfigMap";
import { Drill } from "../parts/Drill";
import { Panel, SharedHover, Stat, State, Timeline, TimeSeries } from "../parts/Graf";
import { PageTitle, Tabs, errText } from "../parts/Parts";

const sum = (p: Point[]) => p.reduce((a, x) => a + x[1], 0);
const ko = (n: number) => n.toLocaleString("ko-KR");
const Suspect = () => <span className="badge badge-bad ml-1">주입 의심</span>;
const saved = (s: Stored | null) => { try { if (s) sessionStorage.setItem(KEY, JSON.stringify(s)); else sessionStorage.removeItem(KEY); } catch { /* 저장소를 못 쓰면 띠만 남지 않는다 */ } };
const readSaved = (): Stored | null => { try { return readStored(sessionStorage.getItem(KEY), Date.now()); } catch { return null; } };
type Seen = Mine & { case: string | null; opened_at: string };
type TabKey = "map" | "now" | "all" | "security";

export default function Monitor() {
  const [hours, setHours] = useState(24);
  const [d, setD] = useState<MonitorData | null>(null);
  const [error, setError] = useState("");
  const [drill, setDrill] = useState<DrillBoard | null>(null);
  const [tab, setTab] = useState<TabKey>("map");
  const [stored, setStored] = useState<Stored | null>(readSaved);  // 이 브라우저가 시작한 조사(세션 저장소)
  const [mine, setMine] = useState<Seen | null>(null);
  const keep = useRef(stored);
  const change = useCallback((s: Stored | null) => { keep.current = s; saved(s); setStored(s); }, []);
  const running = drill?.on ? drill.running : null;
  const ms = refreshMs(running, stored);

  const load = useCallback(async (auto: boolean) => {
    try { setD(await get<MonitorData>(`op/monitor?hours=${hours}${auto ? "&auto=1" : ""}`)); setError(""); } catch (e) { setError(errText(e)); }
    try { setDrill(await get<DrillBoard>("op/drills")); } catch { setDrill(null); }  // 체험이 꺼진 서버는 구역이 없다
    const s = readSaved();  // 끝난 지 10분이 지난 띠는 여기서 지워진다
    if (!s) { if (keep.current) change(null); setMine(null); return; }
    try {
      const i = await get<InvestigationDetail>(`op/investigations/${s.seq}`);
      setMine({ status: i.status, alerts: i.alerts.length, case: i.drill?.case ?? null, opened_at: i.opened_at });
    } catch { change(null); setMine(null); }
  }, [hours, change]);
  useEffect(() => {
    void load(false);
    const tick = () => { if (!document.hidden) void load(true); };
    const t = setInterval(tick, ms);
    document.addEventListener("visibilitychange", tick);
    return () => { clearInterval(t); document.removeEventListener("visibilitychange", tick); };
  }, [load, ms]);

  const stage = stageOf({ running, seq: stored?.seq ?? null, mine, open: d ? d.open.length : null });
  useEffect(() => {  // 끝난 때를 처음 본 시각부터 10분 동안 띠를 남긴다
    if (stored && ENDED.includes(stage)) { const n = markEnded(stored, stage, Date.now()); if (n !== stored) change(n); }
  }, [stage, stored, change]);
  const started = useCallback((seq: number, group: string) => { setMine(null); change(startStored(seq)); const to = tabAfterStart(group); if (to) setTab(to); void load(true); }, [change, load]);
  const reloadDrill = useCallback(async () => { try { setDrill(await get<DrillBoard>("op/drills")); } catch { setDrill(null); } }, []);

  // 체험 구역(문제 목록)은 탭과 판 아래에 둔다: 구성도가 첫 화면에 보이게 한다. 단계 띠만 맨 위다.
  const tryout = drill?.on && !["wait", "working", "other"].includes(stage)
    ? <div className="mt-8"><Drill b={drill} reload={reloadDrill} where="monitor" onStarted={started} /></div> : null;

  return (
    <div>
      <PageTitle title="모니터링">
        {d && <span className="text-[12px] text-ink-2">{dt(d.as_of, true)}</span>}
        <select className="inp w-auto!" aria-label="기간" value={hours} onChange={(e) => setHours(Number(e.target.value))}>
          {RANGES.map(([h, label]) => <option key={h} value={h}>{label}</option>)}
        </select>
        <button className="btn" title={`지금 갱신(${refreshLabel(ms)}마다 자동)`} onClick={() => void load(false)}>
          <svg width="14" height="14" viewBox="0 0 16 16" className="mr-1.5 inline-block align-[-2px]" aria-hidden="true">
            <path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9M13.5 1.5v3h-3" fill="none" stroke="currentColor" strokeWidth="1.5" />
          </svg>갱신 {refreshLabel(ms)}
        </button>
      </PageTitle>
      {drill?.on && (
        <>
          <Flow stage={stage} seq={stored?.seq ?? null} running={running} mine={mine} asOf={d?.as_of ?? null} />
        </>
      )}
      {error && <div className="gf-down" role="alert">{error}{d && ` ${dt(d.as_of, true)}에 수집한 화면입니다.`}</div>}
      {d ? <Board d={d} below={tryout} tab0={tab} setTab={setTab} /> : tryout}
    </div>
  );
}

/** 체험의 단계 띠(AI 02 9.9.1절 3). 감지는 운영 수집기가, 조사는 경보 조사 에이전트가 한다고 쓴다. */
function Flow({ stage, seq, running, mine, asOf }: { stage: ReturnType<typeof stageOf>; seq: number | null; running: number | null; mine: Seen | null; asOf: string | null }) {
  if (stage === "none") return null;
  const live = liveText(mine?.case);
  if (stage === "failed") {
    return (
      <div className="gf-flow bad" role="alert"><div><b>조사에 실패했습니다.</b>{" "}
        {mine && mine.alerts === 0 ? `운영 수집기의 경보가 오지 않아 조사를 시작하지 못했습니다. ${live?.back ?? ""}` : "경보를 직접 확인해 주세요."}</div>
        {seq != null && <Link className="btn" to={`/investigations/${seq}`}>조사 보기</Link>}</div>
    );
  }
  const t = stageText(stage, live?.did, secondsSince(mine?.opened_at, asOf));
  if (!t) return null;
  const to = stage === "other" ? running : seq;
  const link = stage === "working" || stage === "other" ? "조사 보기" : stage === "done" ? "조사 결과 보기" : null;
  return (
    <div className={`gf-flow${stage === "done" || stage === "back" ? " ok" : ""}`} role="status"><div><b>{t.title}</b>{" "}{t.body}</div>
      {link && to != null && <Link className="btn" to={`/investigations/${to}`}>{link}</Link>}</div>
  );
}

function Board({ d, below, tab0, setTab }: { d: MonitorData; below: ReactNode; tab0: TabKey; setTab: (t: TabKey) => void }) {
  const { start, end_sec: end, charts } = d.history;
  const [pick, setPick] = useState<string | null>(null);
  // 예전 허브는 구성·보안 점검 자료를 보내지 않는다
  const tab = (tab0 === "map" && !d.map) || (tab0 === "security" && !d.security) ? "now" : tab0;
  const area = (k: string) => d.areas.find((a) => a.key === k);
  const lv = (k: string) => area(k)?.level ?? "점검 없음";
  const line = (k: string, i = 0): Point[] => charts[k]?.lines[i]?.points ?? [];
  const has = (k: string) => !!charts[k]?.lines.length;
  const silent = d.collector.state !== "정상";

  const svc = area("services")?.checks ?? [];
  const disk = (area("disk")?.checks ?? []).filter((c) => typeof c.metrics.free_pct === "number")
    .sort((a, b) => Number(a.metrics.free_pct) - Number(b.metrics.free_pct))[0];
  const full = (area("backup")?.checks ?? []).filter((c) => c.check_id.endsWith(":full"));
  const fullOk = full.filter((c) => c.level === "정상").length;
  const checks = d.areas.flatMap((a) => a.checks.map((c) => ({ ...c, area: a.label })));
  const chart = (k: string, title: string, unit: string, more: { bars?: boolean; max?: number; limit?: number } = {}) => has(k) && (
    <Panel key={k} title={title} w={6} half><TimeSeries id={k} start={start} end={end} chart={charts[k]} unit={unit} {...more} /></Panel>
  );

  return (
    <>
    <SharedHover>
      {silent && (
        <div className="gf-down" role="alert">
          {d.collector.state === "끊김" ? `${d.collector.silent_min}분 동안 수집기가 응답하지 않았습니다. 마지막 수집 ${dt(d.collector.received_at)}` : "수집기가 연결되지 않았습니다."}
        </div>
      )}
      <Tabs items={[...(d.map ? [{ key: "map" as const, label: "시스템 구성" }] : []), { key: "now" as const, label: "현황" }, { key: "all" as const, label: "전체 지표" }, ...(d.security ? [{ key: "security" as const, label: "보안 점검" }] : [])]} on={tab} onPick={setTab} />
      {tab === "map" && d.map ? <MapTab m={d.map} d={d} pick={pick} onPick={setPick} onSecurity={d.security ? () => setTab("security") : undefined} /> : tab === "security" && d.security ? <SecurityTab sec={d.security} d={d} /> : tab === "now" ? (
        <div className="gf-grid">
          <Stat title="진행 중인 이상" level={d.open[0]?.level ?? (silent ? STALE : "정상")} value={silent && !d.open.length ? "–" : String(d.open.length)} />
          <Stat title="정상 서비스" level={lv("services")} value={svc.length ? String(svc.filter((c) => c.level === "정상" && !c.stale).length) : "–"} unit={svc.length ? `/ ${svc.length}` : undefined} />
          <Stat title="디스크 여유" level={lv("disk")} value={disk ? String(disk.metrics.free_pct) : "–"} unit={disk ? "%" : undefined} />
          <Stat title="방화벽 차단" value={has("firewall") ? ko(sum(line("firewall")) + sum(line("firewall", 1))) : "–"} spark={addSeries(line("firewall"), line("firewall", 1))} />
          <Stat title="원격 로그인 실패" value={has("remote") ? ko(sum(line("remote"))) : "–"} spark={line("remote")} />
          <Stat title="백업 성공" level={!full.length ? "점검 없음" : fullOk === full.length ? "정상" : "상"} value={full.length ? String(fullOk) : "–"} unit={full.length ? `/ ${full.length}` : undefined} />

          <Panel title="상태" w={16}><Timeline start={start} end={end} rows={d.history.rows} /></Panel>
          <Panel title="진행 중인 이상" w={8} scroll>
            {d.open.length === 0 ? <div className="gf-none">{silent ? "수집이 중단됐습니다" : "모두 정상입니다"}</div> : (
              <table className="tbl"><tbody>{d.open.map((o) => (
                <tr key={o.check_id}><td><State level={o.level} /></td><td>{o.title}{o.suspect && <Suspect />}</td><td className="n text-ink-2">{elapsed(o.since, d.as_of)}</td></tr>
              ))}</tbody></table>
            )}
          </Panel>

          {chart("cpu", "서버 CPU", "%", { max: 100, limit: 90 })}
          {chart("memory", "서버 메모리", "%", { max: 100, limit: 90 })}
          {chart("latency", "서비스 응답 시간", " ms")}
          {chart("firewall", "방화벽 차단", "건", { bars: true })}
        </div>
      ) : (
        <div className="gf-grid">
          {chart("disk", "디스크 여유", "%", { max: 100, limit: 20 })}
          {chart("mail", "메일", "통", { bars: true })}
          {chart("remote", "원격 로그인 실패", "회", { bars: true })}
          {chart("db", "DB 로그 사용률", "%", { max: 100, limit: 80 })}
          <Panel title="최근 24시간 변화" w={24} scroll>
            {d.recent.length === 0 ? <div className="gf-none">변화가 없습니다</div> : (
              <table className="tbl"><tbody>{d.recent.map((r) => (
                <tr key={r.alert_seq}>
                  <td className="t w-[110px]">{dt(r.occurred_at).slice(5)}</td><td className="w-[90px]"><State level={r.recovered ? "정상" : r.severity} /></td>
                  <td>{r.title}{r.sample && <span className="badge ml-1">견본</span>}{r.suspect && <Suspect />}</td>
                </tr>
              ))}</tbody></table>
            )}
          </Panel>
          <Panel title="점검 항목" w={24} scroll>
            <table className="tbl"><tbody>{checks.map((c) => (
              <tr key={c.check_id} title={Object.entries(c.metrics).map(([k, v]) => `${k}=${brief(v)}`).join("  ")}>
                <td className="w-[110px]"><State level={c.stale ? STALE : c.level} /></td><td className="w-[110px] whitespace-nowrap text-ink-2">{c.area}</td><td>{c.title}{c.suspect && <Suspect />}</td><td className="t n">{dt(c.checked_at).slice(5)}</td>
              </tr>
            ))}
              {d.areas.filter((a) => a.level === "점검 없음").map((a) => (
                <tr key={a.key}><td><State level={a.level} /></td><td className="whitespace-nowrap text-ink-2">{a.label}</td><td className="text-ink-2" colSpan={2}>수집 설정이 필요합니다.</td></tr>
              ))}
            </tbody></table>
          </Panel>
        </div>
      )}
    </SharedHover>
    {below}
    </>
  );
}

/** 시스템 구성 탭(AI 30): 점검을 구성 그림의 상자에 이어 색으로 보인다. 감지는 운영 수집기가 하고 여기서는 그 결과만 그린다. */
function MapTab({ m, d, pick, onPick, onSecurity }: { m: NonNullable<MonitorData["map"]>; d: MonitorData; pick: string | null; onPick: (id: string) => void; onSecurity?: () => void }) {
  const name = m.rows.flatMap((r) => r.nodes).find((n) => n.id === pick)?.name;
  const list = pick ? checksOf(m, pick) : [];
  const loose = looseBad(m);
  return (
    <div className="gf-grid">
      <Panel title="시스템 구성" w={14}>
        <ConfigMap m={m} pick={pick} onPick={onPick} />
        <div className="mt-2 text-[12px] text-ink-2">{footnote(m.every_sec, d.collector.received_at)}</div>
        <div className="mt-1 text-[12px] text-ink-2">
          구성도에 자리가 없는 점검: {loose.length === 0 ? "모두 정상입니다" : loose.map((c, i) => <span key={c.check_id}>{i > 0 && ", "}{c.title}(<State level={c.stale && c.level === "정상" ? STALE : c.level} />)</span>)}
          {onSecurity && hasSecurityLoose(loose) && <> <button className="link" onClick={onSecurity}>{LINK_TEXT}</button></>}
        </div>
      </Panel>
      <Panel title={name ? `${name}의 점검` : "점검 목록"} w={10} scroll>
        {!pick ? <div className="gf-none">상자를 고르면 이어진 점검이 보입니다</div>
          : list.length === 0 ? <div className="gf-none">{name}에는 이어진 점검이 없습니다 ({boxView(m, pick).state})</div> : (
            <table className="tbl"><tbody>{list.map((c) => (
              <tr key={c.check_id}><td className="w-[110px]"><State level={c.stale && c.level === "정상" ? STALE : c.level} /></td><td>{c.title}{c.suspect && <Suspect />}</td><td className="t n">{dt(c.checked_at, true).slice(5)}</td></tr>
            ))}</tbody></table>
          )}
      </Panel>
    </div>
  );
}

/** 보안 점검 탭(AI 31): 수집기 점검과 허브 경보를 보안 묶음으로 모아 보인다. 새 판정은 없고, 점검이 낸 단계만 쓴다. */
function SecurityTab({ sec, d }: { sec: MonitorSecurity; d: MonitorData }) {
  const { start, end_sec: end, charts } = d.history;
  return (
    <div className="gf-grid">
      {sec.groups.map((g) => {
        const ch = CHART_OF[g.key], chart = ch ? charts[ch.key] : undefined;
        return (
          <Panel key={g.key} w={12} half title={<>{g.label} <State level={g.level} /><span className="float-right text-[12px] font-normal text-ink-2">{recentText(g.recent_24h)}</span></>}>
            <table className="tbl"><tbody>{g.rows.map((r) => (
              <tr key={r.id}>
                <td className="w-[120px]"><State level={rowLevel(r)} /></td>
                <td className={r.off ? "text-ink-2" : ""}>{r.title}</td>
                <td className="t n">{r.at ? dt(r.at, true).slice(5) : ""}</td>
                <td className="w-[70px] whitespace-nowrap text-right">{r.inv_seq != null && <Link className="link" to={`/investigations/${r.inv_seq}`}>조사 보기</Link>}</td>
              </tr>
            ))}</tbody></table>
            {ch && chart?.lines.length ? <div className="mt-2"><div className="mb-1 text-[12px] text-ink-2">{ch.title}</div><TimeSeries id={`sec-${ch.key}`} start={start} end={end} chart={chart} unit={ch.unit} bars /></div> : null}
          </Panel>
        );
      })}
      <Panel title="이 탭이 보지 않는 것" w={24}>
        <table className="tbl"><tbody>{sec.absent.map((a) => (
          <tr key={a.label}><td className="w-[240px]">{a.label}</td><td className="text-ink-2">{a.why}</td></tr>
        ))}</tbody></table>
      </Panel>
    </div>
  );
}
