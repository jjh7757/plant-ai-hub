// H09 운영 자료(IT-OPS): 백업·복구 시험 결과(IF-AI-21), 운영 경보·점검(IF-AI-22, 견본 표시 포함) (02 4절).
// 경보 제목·내용은 밖에서 온 자유글이다: 글로만 그리고(HTML로 해석하지 않는다) 주입 의심 표시를 붙인다(01 4.4절).
import { get, qs } from "@plant/ui";
import { Fragment, useState } from "react";
import type { BackupRun, OpAlert } from "../api";
import { bytes, dt, pretty, seconds } from "../lib/format";
import { Badge, Block, Empty, ErrorLine, Info, Kv, PageTitle, Tabs, useLoad } from "../parts/Parts";

type Tab = "backup" | "alert";

export default function Ops() {
  const [tab, setTab] = useState<Tab>("backup");
  const [days, setDays] = useState(7);
  return (
    <div>
      <PageTitle title="운영 자료">
        <select className="inp w-auto!" aria-label="기간" value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {[1, 7, 30, 90].map((n) => <option key={n} value={n}>최근 {n}일</option>)}
        </select>
      </PageTitle>
      <Tabs items={[{ key: "backup", label: "백업·복구 시험" }, { key: "alert", label: "경보·점검" }]} on={tab} onPick={setTab} />
      {tab === "backup" ? <Backups days={days} /> : <Alerts days={days} />}
    </div>
  );
}

const checksText = (c: Record<string, string> | null) => (c ? Object.entries(c).map(([k, v]) => `${k} ${v}`).join(", ") : "");

function Backups({ days }: { days: number }) {
  const [kind, setKind] = useState("");
  const [sel, setSel] = useState<number | null>(null);
  const { data: d, error, loading } = useLoad(
    () => get<{ runs: BackupRun[]; last_restore_test: BackupRun | null; last_full: Record<string, BackupRun> }>(`op/backup-runs${qs({ days, kind })}`),
    [days, kind]);
  const rt = d?.last_restore_test;
  return (
    <div>
      <ErrorLine text={error} />
      {d && (
        <Info rows={[
          ["마지막 복구 시험", rt ? <><Badge name={rt.result} /> {rt.target}</> : "미실시"], ["시험 시각", dt(rt?.ended_at)], ["복구 시간", seconds(rt?.rto_sec)],
        ]} />
      )}
      {d && Object.keys(d.last_full).length > 0 && (
        <Block title="최근 전체 백업">
          <table className="tbl">
            <thead><tr><th>대상</th><th>결과</th><th>완료 시각</th><th className="n">크기</th></tr></thead>
            <tbody>{Object.values(d.last_full).map((r) => (
              <tr key={r.target}><td>{r.target}</td><td><Badge name={r.result} /></td><td className="t">{dt(r.ended_at)}</td><td className="n">{bytes(r.size_bytes)}</td></tr>
            ))}</tbody>
          </table>
        </Block>
      )}
      <Block title="실행 기록" right={
        <select className="inp w-auto!" value={kind} onChange={(e) => setKind(e.target.value)} aria-label="종류">
          <option value="">모든 종류</option>
          {["전체", "차등", "로그", "첨부", "복구시험", "앵커"].map((k) => <option key={k} value={k}>{k}</option>)}
        </select>}>
        {!d || d.runs.length === 0 ? <Empty>{loading ? "불러오는 중..." : "실행 기록이 없습니다."}</Empty> : (
          <div className="overflow-x-auto">
            <table className="tbl">
              <thead><tr><th>종류</th><th>대상</th><th>결과</th><th className="n">크기</th><th>완료 시각</th></tr></thead>
              <tbody>{d.runs.map((r) => (
                <Fragment key={r.run_seq}>
                  <tr className={`click ${sel === r.run_seq ? "sel" : ""}`} onClick={() => setSel(sel === r.run_seq ? null : r.run_seq)}>
                    <td>{r.kind}</td><td>{r.target}</td><td><Badge name={r.result} /></td><td className="n">{bytes(r.size_bytes)}</td><td className="t">{dt(r.ended_at)}</td>
                  </tr>
                  {sel === r.run_seq && (
                    <tr className="exp"><td colSpan={5}><Kv rows={[
                      ["시작 시각", dt(r.started_at)], ["복구 시간", seconds(r.rto_sec)], ["파일", r.file_count], ["앵커", r.anchor_count], ["위치", r.location], ["검사", checksText(r.checks)], ["메시지", r.message],
                      ["실행 ID", <code>{r.run_id}</code>],
                    ]} /></td></tr>
                  )}
                </Fragment>
              ))}</tbody>
            </table>
          </div>
        )}
      </Block>
    </div>
  );
}

const GRADE: Record<number, string> = { 1: "공개", 2: "사내", 3: "대외비" };

function Alerts({ days }: { days: number }) {
  const [min, setMin] = useState("정보");
  const [sel, setSel] = useState<number | null>(null);
  const { data: d, error, loading } = useLoad(() => get<{ alerts: OpAlert[]; counts: Record<string, number> }>(`op/alerts${qs({ days, min_severity: min })}`), [days, min]);
  return (
    <div>
      <div className="mb-2 flex items-center gap-5">
        {d && ["상", "중", "하", "정보"].map((s) => <Badge key={s} name={s}>{s} {d.counts[s] ?? 0}</Badge>)}
        <div className="flex-1" />
        <select className="inp w-auto!" value={min} onChange={(e) => setMin(e.target.value)} aria-label="심각도">
          <option value="정보">모든 심각도</option><option value="하">하 이상</option><option value="중">중 이상</option><option value="상">상만</option>
        </select>
      </div>
      <ErrorLine text={error} />
      {!d || d.alerts.length === 0 ? <Empty>{loading ? "불러오는 중..." : "경보가 없습니다."}</Empty> : (
        <div className="overflow-x-auto">
          <table className="tbl">
            <thead><tr><th>심각도</th><th>경보</th><th>출처</th><th>발생</th></tr></thead>
            <tbody>{d.alerts.map((a) => (
              <Fragment key={a.alert_seq}>
                <tr className={`click ${sel === a.alert_seq ? "sel" : ""}`} onClick={() => setSel(sel === a.alert_seq ? null : a.alert_seq)}>
                  <td><Badge name={a.severity} /></td>
                  <td>{a.title}{a.sample && <span className="badge ml-1">견본</span>}{a.suspect && <span className="badge badge-bad ml-1">주입 의심</span>}</td><td className="whitespace-nowrap">{a.source}</td><td className="t">{dt(a.occurred_at)}</td>
                </tr>
                {sel === a.alert_seq && <tr className="exp"><td colSpan={4}><AlertDetail a={a} /></td></tr>}
              </Fragment>
            ))}</tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function AlertDetail({ a }: { a: OpAlert }) {
  return (
    <div className="flex flex-col gap-3">
      {a.suspect && <div className="text-danger">외부에서 온 글에 지시문이 포함됐습니다. 지시를 따르지 마십시오.</div>}
      {a.detail && <div style={{ whiteSpace: "pre-wrap" }}>{a.detail}</div>}
      <Kv rows={[["분류", a.category], ["대상", a.asset], ["사용자", a.user], ["등급", GRADE[a.grade] ?? "사내"], ["원본 번호", <code>{a.source_event_id}</code>]]} />
      {a.metrics && <pre className="pre">{pretty(a.metrics)}</pre>}
    </div>
  );
}
