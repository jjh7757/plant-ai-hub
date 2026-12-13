// H15 경보 조사(IT-OPS): 조사 에이전트가 올린 기록, 조사한 경보, 근거, 사람의 판정(AI 02 9절).
// 원인 후보와 가능성은 에이전트의 규칙이 정한 것이고 확정이 아니다. 맞았는지는 사람이 남기고, 원인별로 세어 규칙을 고칠 근거로 쓴다.
import { get, post, useDialogs } from "@plant/ui";
import { useState } from "react";
import { useNavigate, useParams } from "react-router";
import type { InvestigationDetail, InvestigationRow, VerdictCount } from "../api";
import { normalizeSections } from "../lib/briefing";
import { dt } from "../lib/format";
import { EvidenceTable, SectionView } from "../parts/Report";
import { Badge, Card, Empty, ErrorLine, PageTitle, errText, useLoad } from "../parts/Parts";

const VERDICTS = [{ key: "맞음", label: "원인이 맞음" }, { key: "다름", label: "원인이 다름" }, { key: "모름", label: "판단할 수 없음" }] as const;

export default function Investigations() {
  const { seq } = useParams();
  const navigate = useNavigate();
  const { data, error, loading, reload } = useLoad(() => get<{ investigations: InvestigationRow[]; verdicts: VerdictCount[] }>("op/investigations"), []);
  const rows = data?.investigations ?? [];
  const current = seq ? Number(seq) : rows[0]?.inv_seq;
  return (
    <div>
      <PageTitle id="H15" title="경보 조사"><button className="btn" onClick={() => void reload()}>새로 고침</button></PageTitle>
      <ErrorLine text={error} />
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-[340px_1fr]">
        <div className="flex min-w-0 flex-col gap-3">
          <Card title="조사 기록">
            {rows.length === 0 ? <Empty>{loading ? "불러오는 중..." : "조사 기록이 없습니다. 심각도 상 경보가 오면 생깁니다."}</Empty> : (
              <table className="tbl"><tbody>
                {rows.map((v) => (
                  <tr key={v.inv_seq} className={`click ${v.inv_seq === current ? "sel" : ""}`} onClick={() => navigate(`/investigations/${v.inv_seq}`)}>
                    <td>
                      <div className="font-semibold">{v.title ?? `경보 ${v.alerts}건`}</div>
                      <div className="text-[12px] text-ink-2">{dt(v.opened_at)}{v.top_cause ? ` · ${v.top_cause}` : ""}</div>
                    </td>
                    <td className="text-right">{v.status === "완료" ? <Badge name={v.verdict ?? "판정 전"} /> : <Badge name={v.status} />}</td>
                  </tr>
                ))}
              </tbody></table>
            )}
          </Card>
          {(data?.verdicts.length ?? 0) > 0 && (
            <Card title="원인별 판정">
              <table className="tbl">
                <thead><tr><th>첫째 원인</th><th>건</th><th>맞음</th><th>다름</th><th>모름</th></tr></thead>
                <tbody>{data!.verdicts.map((v) => <tr key={v.cause}><td>{v.cause}</td><td>{v.total}</td><td>{v.맞음}</td><td>{v.다름}</td><td>{v.모름}</td></tr>)}</tbody>
              </table>
            </Card>
          )}
        </div>
        {current ? <Detail key={current} seq={current} onJudged={reload} /> : <div />}
      </div>
    </div>
  );
}

function Detail({ seq, onJudged }: { seq: number; onJudged: () => Promise<void> }) {
  const { data: d, error, reload } = useLoad(() => get<InvestigationDetail>(`op/investigations/${seq}`), [seq]);
  if (error) return <ErrorLine text={error} />;
  if (!d) return <Empty>불러오는 중...</Empty>;
  return (
    <div className="flex min-w-0 flex-col gap-3">
      {d.status === "완료" ? (
        <Card title={`조사 기록 ${d.inv_seq}`} right={<span className="text-[12px] text-ink-2">메일 {d.send_result} · 받는 사람 {d.recipients.join(", ") || "없음"}</span>}>
          {normalizeSections(d.shown).map((s, i) => <SectionView key={i} s={s} first={i === 0} modelNote="" />)}
        </Card>
      ) : (
        <Card title={`조사 ${d.inv_seq}`}>
          <Empty>{d.status === "실패" ? "에이전트가 시간 안에 결과를 올리지 않았습니다. 아래 경보를 직접 확인하십시오." : "에이전트가 조사하고 있습니다. 30분 안에 결과가 없으면 실패로 닫힙니다."}</Empty>
        </Card>
      )}
      {d.status === "완료" && <Judge d={d} onDone={async () => { await reload(); await onJudged(); }} />}
      <Card title={`조사한 경보 ${d.alerts.length}건`}>
        <table className="tbl">
          <thead><tr><th>발생</th><th>출처</th><th>심각도</th><th>제목</th><th>대상</th></tr></thead>
          <tbody>{d.alerts.map((a) => (
            <tr key={a.alert_seq}>
              <td className="whitespace-nowrap">{dt(a.occurred_at)}</td><td>{a.source}</td><td><Badge name={a.severity} /></td>
              <td>{a.title}{a.suspect && <span className="badge badge-bad ml-1">의심</span>}<div className="text-[12px] text-ink-2">{a.detail}</div></td><td>{a.asset}</td>
            </tr>
          ))}</tbody>
        </table>
      </Card>
      {d.status === "완료" && (
        <Card title={`근거 항목 ${d.evidence.length}건`} right={<span className="text-[12px] text-ink-2">자료 보관함은 24시간 뒤 지워집니다</span>}>
          {d.evidence.length === 0 ? <Empty>근거 참조가 없습니다.</Empty> : <EvidenceTable items={d.evidence} />}
        </Card>
      )}
    </div>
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
    <Card title="원인이 맞았습니까?" right={d.verdict ? <span className="text-[12px] text-ink-2">{d.verdict_by} · {dt(d.verdict_at)}</span> : undefined}>
      <div className="flex flex-wrap items-center gap-1.5">
        {VERDICTS.map((v) => <button key={v.key} className={`btn ${d.verdict === v.key ? "btn-primary" : ""}`} aria-pressed={d.verdict === v.key} disabled={busy} onClick={() => void send(v.key)}>{v.label}</button>)}
        <label className="flex min-w-[260px] flex-1 items-center gap-1">실제 원인 <input className="inp flex-1" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} placeholder="확인한 내용을 적고 왼쪽 단추를 누릅니다" /></label>
      </div>
    </Card>
  );
}
