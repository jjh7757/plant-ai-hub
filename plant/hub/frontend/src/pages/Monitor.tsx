// H14 모니터링(IT-OPS): 숫자, 시간대별 상태, 시계열, 진행 중인 이상, 최근 변화, 점검 목록(02 4.6절). `GET /api/v1/op/monitor` 하나로 받는다.
// 1분마다 스스로 갱신한다. 이 갱신(auto=1)은 로그인 시간을 늘리지 않고, 화면이 가려져 있으면 쉰다.
// 제목에는 밖에서 온 글이 섞일 수 있다: 글로만 그리고 주입 의심 표시를 붙인다(01 4.4절).
import { get } from "@plant/ui";
import { useCallback, useEffect, useState } from "react";
import type { MonitorData } from "../api";
import { brief, dt } from "../lib/format";
import { addSeries, elapsed, RANGES, STALE, stateColor, type Point } from "../lib/monitor";
import { Panel, SharedHover, Stat, State, Timeline, TimeSeries } from "../parts/Graf";
import { errText } from "../parts/Parts";

const EVERY_MS = 60_000;
const sum = (p: Point[]) => p.reduce((a, x) => a + x[1], 0);
const ko = (n: number) => n.toLocaleString("ko-KR");
const Suspect = () => <span className="gf-tag" style={{ color: stateColor("상") }}>주입 의심</span>;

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
      <div className="gf-bar">
        <h1>서버·보안 모니터링</h1>
        <div className="flex-1" />
        {d && <span className="text-[12px] text-ink-2">{dt(d.as_of, true)}</span>}
        <select className="gf-ctl" aria-label="기간" value={hours} onChange={(e) => setHours(Number(e.target.value))}>
          {RANGES.map(([h, label]) => <option key={h} value={h}>{label}</option>)}
        </select>
        <button className="gf-ctl" title="지금 갱신(1분마다 자동)" onClick={() => void load(false)}>
          <svg width="14" height="14" viewBox="0 0 16 16" className="mr-1.5 inline-block align-[-2px]" aria-hidden="true">
            <path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9M13.5 1.5v3h-3" fill="none" stroke="currentColor" strokeWidth="1.5" />
          </svg>갱신 1분
        </button>
      </div>
      {error && <div className="gf-down" role="alert">{error}{d && ` ${dt(d.as_of, true)}에 받은 내용입니다.`}</div>}
      {d && <Board d={d} />}
    </div>
  );
}

function Board({ d }: { d: MonitorData }) {
  const { start, end_sec: end, charts } = d.history;
  const area = (k: string) => d.areas.find((a) => a.key === k);
  const lv = (k: string) => area(k)?.level ?? "점검 없음";
  const line = (k: string, i = 0): Point[] => charts[k]?.lines[i]?.points ?? [];
  const has = (k: string) => !!charts[k]?.lines.length;
  const sub = (k: string, text: string) => (lv(k) === STALE ? STALE : lv(k) === "점검 없음" ? "수집 설정 없음" : text);
  const silent = d.collector.state !== "정상";

  const svc = area("services")?.checks ?? [];
  const disk = (area("disk")?.checks ?? []).filter((c) => typeof c.metrics.free_pct === "number")
    .sort((a, b) => Number(a.metrics.free_pct) - Number(b.metrics.free_pct))[0];
  const backup = area("backup")?.checks ?? [];
  const full = backup.filter((c) => c.check_id.endsWith(":full"));
  const fullOk = full.filter((c) => c.level === "정상").length;
  const restore = backup.find((c) => c.check_id === "backup:restore");
  const count = (l: string) => d.open.filter((o) => o.level === l).length;
  const off = d.areas.filter((a) => a.level === "점검 없음" && a.key !== "backup").map((a) => ({ key: a.key, label: a.label, spans: [], note: "수집 설정 없음" }));
  const checks = d.areas.flatMap((a) => a.checks.map((c) => ({ ...c, area: a.label })));

  return (
    <SharedHover>
      {silent && (
        <div className="gf-down" role="alert">
          {d.collector.state === "끊김"
            ? `수집기 응답 없음 · ${d.collector.silent_min}분째 · 마지막 ${dt(d.collector.received_at)}`
            : "수집기가 아직 보고하지 않았습니다. plantcollect와 연동 키를 확인하십시오."}
        </div>
      )}
      <div className="gf-grid">
        <Stat title="서비스" level={lv("services")} value={svc.length ? String(svc.filter((c) => c.level === "정상" && !c.stale).length) : "–"}
          unit={svc.length ? `/ ${svc.length}` : undefined} sub={sub("services", "응답")} />
        <Stat title="진행 중인 이상" level={d.open[0]?.level ?? (silent ? STALE : "정상")} value={silent && !d.open.length ? "–" : String(d.open.length)}
          sub={["상", "중", "하"].filter(count).map((l) => `${l} ${count(l)}`).join(" · ") || (silent ? STALE : "없음")} />
        <Stat title="디스크 여유" level={lv("disk")} value={disk ? String(disk.metrics.free_pct) : "–"} unit={disk ? "%" : undefined} sub={sub("disk", disk?.asset ?? "")} />
        <Stat title="방화벽 차단" value={has("firewall") ? ko(sum(line("firewall")) + sum(line("firewall", 1))) : "–"} spark={addSeries(line("firewall"), line("firewall", 1))}
          sub={sub("firewall", `사내 ${ko(sum(line("firewall")))} · 밖에서 ${ko(sum(line("firewall", 1)))}`)} />
        <Stat title="메일 반송" value={has("mail") ? ko(sum(line("mail", 1))) : "–"} spark={line("mail", 1)} sub={sub("mail", `보냄 ${ko(sum(line("mail")))}`)} />
        <Stat title="로그인 실패" value={has("remote") ? ko(sum(line("remote"))) : "–"} spark={line("remote")} sub={sub("remote", "원격 접속")} />
        <Stat title="전체 백업" level={!full.length ? "점검 없음" : fullOk === full.length ? "정상" : "상"} value={full.length ? String(fullOk) : "–"}
          unit={full.length ? `/ ${full.length}` : undefined} sub={full.length ? "24시간 안 성공" : "보고 없음"} />
        <Stat title="복구 시험" level={restore?.level ?? "점검 없음"} value={restore?.checked_at ? elapsed(restore.checked_at, d.as_of).split(" ")[0]! : "–"}
          unit={restore?.checked_at ? "전" : undefined} sub={!restore ? "보고 없음" : restore.level === "정상" ? `성공 · ${restore.asset ?? ""}` : restore.title} />

        <Panel title="상태" w={16}><Timeline start={start} end={end} rows={[...d.history.rows, ...off]} /></Panel>
        <Panel title="진행 중인 이상" w={8} scroll>
          {d.open.length === 0 ? <div className="gf-none">{silent ? "지금은 알 수 없음" : "없음"}</div> : (
            <table className="gf-tbl">
              <thead><tr><th>상태</th><th>내용</th><th className="n">지속</th></tr></thead>
              <tbody>{d.open.map((o) => (
                <tr key={o.check_id}><td><State level={o.level} /></td><td>{o.title}{o.suspect && <Suspect />}</td><td className="n">{elapsed(o.since, d.as_of)}</td></tr>
              ))}</tbody>
            </table>
          )}
        </Panel>

        <Panel title="서버 CPU" w={6} half><TimeSeries id="cpu" start={start} end={end} chart={charts.cpu} unit="%" max={100} limit={90} /></Panel>
        <Panel title="서버 메모리" w={6} half><TimeSeries id="memory" start={start} end={end} chart={charts.memory} unit="%" max={100} limit={90} /></Panel>
        <Panel title="서비스 응답 시간" w={6} half><TimeSeries id="latency" start={start} end={end} chart={charts.latency} unit=" ms" /></Panel>
        <Panel title="디스크 여유" w={6} half><TimeSeries id="disk" start={start} end={end} chart={charts.disk} unit="%" max={100} limit={20} /></Panel>
        <Panel title="방화벽 차단" w={6} half><TimeSeries id="firewall" start={start} end={end} chart={charts.firewall} unit="건" bars /></Panel>
        <Panel title="메일" w={6} half><TimeSeries id="mail" start={start} end={end} chart={charts.mail} unit="통" bars /></Panel>
        <Panel title="원격 접속 로그인 실패" w={6} half><TimeSeries id="remote" start={start} end={end} chart={charts.remote} unit="번" bars /></Panel>
        <Panel title="DB 로그 사용률" w={6} half><TimeSeries id="db" start={start} end={end} chart={charts.db} unit="%" max={100} limit={80} /></Panel>

        <Panel title="최근 24시간 변화" w={10} h={320} scroll>
          {d.recent.length === 0 ? <div className="gf-none">없음</div> : (
            <table className="gf-tbl">
              <thead><tr><th>시각</th><th>상태</th><th>내용</th></tr></thead>
              <tbody>{d.recent.map((r) => (
                <tr key={r.alert_seq}>
                  <td className="t">{dt(r.occurred_at).slice(5)}</td><td><State level={r.recovered ? "정상" : r.severity} /></td>
                  <td>{r.title}{r.sample && <span className="gf-tag">견본</span>}{r.suspect && <Suspect />}</td>
                </tr>
              ))}</tbody>
            </table>
          )}
        </Panel>
        <Panel title="점검" w={14} h={320} scroll>
          <table className="gf-tbl">
            <thead><tr><th>상태</th><th>구역</th><th>점검</th><th>마지막</th><th>값</th></tr></thead>
            <tbody>{checks.map((c) => (
              <tr key={c.check_id}>
                <td><State level={c.stale ? STALE : c.level} /></td><td className="whitespace-nowrap">{c.area}</td><td>{c.title}{c.suspect && <Suspect />}</td>
                <td className="t">{dt(c.checked_at).slice(5)}</td>
                <td className="text-[12px] break-all text-ink-2">{Object.entries(c.metrics).map(([k, v]) => `${k}=${brief(v)}`).join("  ")}</td>
              </tr>
            ))}</tbody>
          </table>
        </Panel>
      </div>
    </SharedHover>
  );
}
