// H14 모니터링(IT-OPS): 숫자, 시간대별 상태, 시계열, 진행 중인 이상, 최근 변화, 점검 목록(02 4.6절). `GET /api/v1/op/monitor` 하나로 받는다.
// 1분마다 스스로 갱신한다. 이 갱신(auto=1)은 로그인 시간을 늘리지 않고, 화면이 가려져 있으면 쉰다.
// 제목에는 밖에서 온 글이 섞일 수 있다: 글로만 그리고 주입 의심 표시를 붙인다(01 4.4절).
import { get } from "@plant/ui";
import { useCallback, useEffect, useState } from "react";
import type { MonitorData } from "../api";
import { brief, dt } from "../lib/format";
import { addSeries, elapsed, RANGES, STALE, type Point } from "../lib/monitor";
import { Panel, SharedHover, Stat, State, Timeline, TimeSeries } from "../parts/Graf";
import { PageTitle, Tabs, errText } from "../parts/Parts";

const EVERY_MS = 60_000;
const sum = (p: Point[]) => p.reduce((a, x) => a + x[1], 0);
const ko = (n: number) => n.toLocaleString("ko-KR");
const Suspect = () => <span className="badge badge-bad ml-1">주입 의심</span>;

export default function Monitor() {
  const [hours, setHours] = useState(24);
  const [d, setD] = useState<MonitorData | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async (auto: boolean) => {
    try { setD(await get<MonitorData>(`op/monitor?hours=${hours}${auto ? "&auto=1" : ""}`)); setError(""); } catch (e) { setError(errText(e)); }
  }, [hours]);
  useEffect(() => {
    void load(false);
    const tick = () => { if (!document.hidden) void load(true); };
    const t = setInterval(tick, EVERY_MS);
    document.addEventListener("visibilitychange", tick);
    return () => { clearInterval(t); document.removeEventListener("visibilitychange", tick); };
  }, [load]);

  return (
    <div>
      <PageTitle title="모니터링">
        {d && <span className="text-[12px] text-ink-2">{dt(d.as_of, true)}</span>}
        <select className="inp w-auto!" aria-label="기간" value={hours} onChange={(e) => setHours(Number(e.target.value))}>
          {RANGES.map(([h, label]) => <option key={h} value={h}>{label}</option>)}
        </select>
        <button className="btn" title="지금 갱신(1분마다 자동)" onClick={() => void load(false)}>
          <svg width="14" height="14" viewBox="0 0 16 16" className="mr-1.5 inline-block align-[-2px]" aria-hidden="true">
            <path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9M13.5 1.5v3h-3" fill="none" stroke="currentColor" strokeWidth="1.5" />
          </svg>갱신 1분
        </button>
      </PageTitle>
      {error && <div className="gf-down" role="alert">{error}{d && ` ${dt(d.as_of, true)}에 수집한 화면입니다.`}</div>}
      {d && <Board d={d} />}
    </div>
  );
}

function Board({ d }: { d: MonitorData }) {
  const { start, end_sec: end, charts } = d.history;
  const [tab, setTab] = useState<"now" | "all">("now");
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
    <SharedHover>
      {silent && (
        <div className="gf-down" role="alert">
          {d.collector.state === "끊김" ? `${d.collector.silent_min}분 동안 수집기가 응답하지 않았습니다. 마지막 수집 ${dt(d.collector.received_at)}` : "수집기가 연결되지 않았습니다."}
        </div>
      )}
      <Tabs items={[{ key: "now", label: "현황" }, { key: "all", label: "전체 지표" }]} on={tab} onPick={setTab} />
      {tab === "now" ? (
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
  );
}
