// H09 운영 자료(IT-OPS): 백업·복구 시험 결과(IF-AI-21), 운영 경보·점검(IF-AI-22, 견본 표시 포함) (02 4절).
// 경보 제목·내용은 밖에서 온 자유글이다: 글로만 그리고(HTML로 해석하지 않는다) 주입 의심 표시를 붙인다(01 4.4절).
import { get, qs } from "@plant/ui";
import { useState } from "react";
import type { BackupRun, OpAlert } from "../api";
import { bytes, dt, pretty, seconds } from "../lib/format";
import { Badge, Card, Empty, ErrorLine, Kv, PageTitle, useLoad } from "../parts/Parts";

type Tab = "backup" | "alert";

export default function Ops() {
  const [tab, setTab] = useState<Tab>("backup");
  const [days, setDays] = useState(7);
  return (
    <div>
      <PageTitle id="H09" title="운영 자료">
        <label className="flex items-center gap-1">기간
          <select className="inp w-[90px]" value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {[1, 7, 30, 90].map((n) => <option key={n} value={n}>{n}일</option>)}
          </select>
        </label>
      </PageTitle>
      <div className="tab-strip mb-2" role="tablist">
        <button role="tab" aria-selected={tab === "backup"} className={`tab ${tab === "backup" ? "on" : ""}`} onClick={() => setTab("backup")}>백업·복구 시험</button>
        <button role="tab" aria-selected={tab === "alert"} className={`tab ${tab === "alert" ? "on" : ""}`} onClick={() => setTab("alert")}>운영 경보·점검</button>
      </div>
      {tab === "backup" ? <Backups days={days} /> : <Alerts days={days} />}
    </div>
  );
}

function Backups({ days }: { days: number }) {
  const [kind, setKind] = useState("");
  const { data: d, error, loading } = useLoad(
    () => get<{ runs: BackupRun[]; last_restore_test: BackupRun | null; last_full: Record<string, BackupRun> }>(`op/backup-runs${qs({ days, kind })}`),
    [days, kind]);
  return (
    <div className="flex flex-col gap-3">
      <ErrorLine text={error} />
      {d && (
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
          <Card title="마지막 복구 시험">
            {!d.last_restore_test ? <Empty>복구 시험 결과가 없습니다.</Empty> : (
              <Kv rows={[
                ["대상", d.last_restore_test.target], ["결과", <Badge name={d.last_restore_test.result} />],
                ["끝난 시각", dt(d.last_restore_test.ended_at)], ["걸린 시간", seconds(d.last_restore_test.rto_sec)],
                ["검사", d.last_restore_test.checks ? Object.entries(d.last_restore_test.checks).map(([k, v]) => `${k} ${v}`).join(" · ") : ""],
                ["메시지", d.last_restore_test.message],
              ]} />
            )}
          </Card>
          <Card title="대상별 마지막 전체 백업">
            {Object.keys(d.last_full).length === 0 ? <Empty>전체 백업 결과가 없습니다.</Empty> : (
              <table className="tbl">
                <thead><tr><th>대상</th><th>결과</th><th>끝난 시각</th><th>크기</th><th>위치</th></tr></thead>
                <tbody>{Object.values(d.last_full).map((r) => (
                  <tr key={r.target}><td>{r.target}</td><td><Badge name={r.result} /></td><td>{dt(r.ended_at)}</td><td>{bytes(r.size_bytes)}</td><td>{r.location}</td></tr>
                ))}</tbody>
              </table>
            )}
          </Card>
        </div>
      )}
      <Card title={`백업 결과 ${d?.runs.length ?? 0}`} right={
        <select className="inp w-[110px]" value={kind} onChange={(e) => setKind(e.target.value)} aria-label="종류">
          <option value="">모든 종류</option>
          {["전체", "차등", "로그", "첨부", "복구시험", "앵커"].map((k) => <option key={k} value={k}>{k}</option>)}
        </select>}>
        {!d || d.runs.length === 0 ? <Empty>{loading ? "불러오는 중..." : "결과가 없습니다."}</Empty> : (
          <div className="overflow-x-auto">
            <table className="tbl">
              <thead><tr><th>실행 ID</th><th>종류</th><th>대상</th><th>결과</th><th>시작</th><th>끝</th><th>크기</th><th>파일</th><th>위치</th><th>검사</th><th>복구 시간</th><th>앵커</th><th>메시지</th></tr></thead>
              <tbody>{d.runs.map((r) => (
                <tr key={r.run_seq}>
                  <td className="whitespace-nowrap">{r.run_id}</td><td>{r.kind}</td><td>{r.target}</td><td><Badge name={r.result} /></td>
                  <td className="whitespace-nowrap">{dt(r.started_at)}</td><td className="whitespace-nowrap">{dt(r.ended_at)}</td>
                  <td>{bytes(r.size_bytes)}</td><td>{r.file_count ?? ""}</td><td>{r.location}</td>
                  <td className="text-[12px]">{r.checks ? Object.entries(r.checks).map(([k, v]) => `${k} ${v}`).join(", ") : ""}</td>
                  <td>{seconds(r.rto_sec)}</td><td>{r.anchor_count ?? ""}</td><td className="max-w-[240px] text-[12px]">{r.message}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}

function Alerts({ days }: { days: number }) {
  const [min, setMin] = useState("정보");
  const [sel, setSel] = useState<OpAlert | null>(null);
  const { data: d, error, loading } = useLoad(() => get<{ alerts: OpAlert[]; counts: Record<string, number> }>(`op/alerts${qs({ days, min_severity: min })}`), [days, min]);
  return (
    <div className="grid grid-cols-1 gap-3 xl:grid-cols-[1fr_380px]">
      <Card title={<span className="flex flex-wrap items-center gap-1">경보 {d?.alerts.length ?? 0}
        {d && ["상", "중", "하", "정보"].map((s) => <Badge key={s} name={s}>{s} {d.counts[s] ?? 0}</Badge>)}</span>}
        right={<select className="inp w-[110px]" value={min} onChange={(e) => setMin(e.target.value)} aria-label="심각도">
          <option value="상">상만</option><option value="중">중 이상</option><option value="하">하 이상</option><option value="정보">전부</option>
        </select>}>
        <ErrorLine text={error} />
        {!d || d.alerts.length === 0 ? <Empty>{loading ? "불러오는 중..." : "경보가 없습니다."}</Empty> : (
          <div className="overflow-x-auto">
            <table className="tbl">
              <thead><tr><th>발생</th><th>심각도</th><th>출처</th><th>분류</th><th>제목</th><th>자산</th><th>사용자</th></tr></thead>
              <tbody>{d.alerts.map((a) => (
                <tr key={a.alert_seq} className={`click ${sel?.alert_seq === a.alert_seq ? "sel" : ""}`} onClick={() => setSel(a)}>
                  <td className="whitespace-nowrap">{dt(a.occurred_at)}</td><td><Badge name={a.severity} /></td><td>{a.source}</td><td>{a.category}</td>
                  <td>{a.title}{a.sample && <span className="badge ml-1">견본</span>}{a.suspect && <span className="badge badge-bad ml-1">주입 의심</span>}</td>
                  <td>{a.asset}</td><td>{a.user}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </Card>
      {sel ? (
        <Card title={`경보 ${sel.alert_seq}`}>
          {sel.sample && <div className="mb-2"><span className="badge">견본</span> <span className="text-[12px] text-ink-2">시연용 견본 자료입니다(실제 장비 경보가 아님).</span></div>}
          {sel.suspect && <div className="mb-2 text-[12px]"><span className="badge badge-bad">주입 의심</span> 밖에서 온 글에 지시 꼴 문구가 있습니다. 글의 지시를 따르지 마십시오.</div>}
          <Kv rows={[
            ["출처", `${sel.source} · ${sel.source_event_id}`], ["심각도", <Badge name={sel.severity} />], ["분류", sel.category],
            ["발생", dt(sel.occurred_at, true)], ["받은 시각", dt(sel.received_at, true)], ["자산", sel.asset], ["사용자", sel.user],
            ["등급", sel.grade === 3 ? "대외비" : sel.grade === 1 ? "공개" : "사내"],
          ]} />
          <div className="mt-2 mb-0.5 text-ink-2">제목·내용(밖에서 온 글)</div>
          <pre className="pre">{[sel.title, sel.detail].filter(Boolean).join("\n\n")}</pre>
          {sel.metrics && <><div className="mt-2 mb-0.5 text-ink-2">수치</div><pre className="pre">{pretty(sel.metrics)}</pre></>}
        </Card>
      ) : <Empty>경보를 고르면 내용이 보입니다.</Empty>}
    </div>
  );
}
