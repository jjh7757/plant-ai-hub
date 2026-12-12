// H02 대시보드(IT-OPS): 오늘 아침 점검, 승인 대기, 게이트웨이 요약(호출·차단·거른 글·주입 의심·한도), 차단 스위치,
// 마지막 복구 시험, 감사 무결성과 앵커 수거(01 7절). `GET /api/v1/sy/dashboard` 하나로 받는다.
import { get } from "@plant/ui";
import { Link } from "react-router";
import type { ApprovalRequest } from "../api";
import { dt, seconds } from "../lib/format";
import { Badge, Card, Empty, ErrorLine, Kv, PageTitle, useLoad } from "../parts/Parts";

interface Dash {
  as_of: string;
  briefing: { briefing_seq: number; brief_date: string; is_today: boolean; title: string | null; lines: string[]; model_used: boolean; send_result: string | null; created_at: string } | null;
  approvals: { pending: number; items: ApprovalRequest[] };
  hub: {
    job_failures: { job: string; started_at: string }[]; job_failure_count: number;
    last_verify: { at: string; result: string } | null; last_anchor_seq: number | null; last_anchor_at: string | null;
    anchor_collected_upto: number | null; anchor_collected_at: string | null; anchor_uncollected_over_1h: boolean;
    llm_switch: { enabled: boolean; file_enabled: boolean; screen_enabled: boolean; changed_at: string | null };
    llm_breaker: string; llm_breaker_detail: { provider: string; changed_at: string | null; open_until: string | null };
    suspended_agents: string[]; gateway_24h: Record<string, number>;
  };
  last_restore_test: { run_id: string; target: string; result: string; ended_at: string | null; rto_sec: number | null; message: string | null } | null;
  alerts_24h: Record<string, number>;
}

const GW_LABELS: [string, string][] = [
  ["llm_calls", "모델 호출"], ["llm_ok", "성공"], ["llm_provider_fail", "공급자 실패"], ["llm_disabled", "차단 스위치로 거절"],
  ["llm_breaker_refused", "차단기로 거절"], ["quota_exhausted", "한도 소진"], ["leak_suspect", "거른 글(leak_suspect)"],
  ["llm_suspect", "주입 의심(모델 자료)"], ["suspect", "주입 의심(도구 결과)"], ["tool_calls", "도구 호출"], ["refused", "도구 거부"],
  ["sent", "보냄"], ["meta_only", "메타데이터만"], ["excluded", "제외"],
];

export default function Dashboard() {
  const { data: d, error, reload } = useLoad(() => get<Dash>("sy/dashboard"), []);
  return (
    <div>
      <PageTitle id="H02" title="대시보드">
        {d && <span className="text-[12px] text-ink-2">기준 {dt(d.as_of)}</span>}
        <button className="btn" onClick={() => void reload()}>새로 고침</button>
      </PageTitle>
      <ErrorLine text={error} />
      {d && (
        <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
          <Card title="오늘 아침 점검" right={d.briefing && <Link className="text-accent underline" to={`/briefings/${d.briefing.briefing_seq}`}>열기</Link>}>
            {!d.briefing ? <Empty>아직 브리핑이 없습니다.</Empty> : (
              <div>
                {!d.briefing.is_today && <div className="mb-1"><span className="badge badge-warn">오늘 브리핑 없음 · 마지막 {d.briefing.brief_date}</span></div>}
                <div className="mb-1 font-semibold">{d.briefing.title}</div>
                {d.briefing.lines.map((ln, i) => <div key={i}>{ln}</div>)}
                <div className="mt-1 flex flex-wrap gap-1">
                  {d.briefing.model_used ? <span className="badge badge-info">모델 의견 있음</span> : <span className="badge badge-warn">대체 경로(모델 쓰지 않음)</span>}
                  <Badge name={d.briefing.send_result}>메일 {d.briefing.send_result}</Badge>
                  <span className="text-[12px] text-ink-2">{dt(d.briefing.created_at)}</span>
                </div>
              </div>
            )}
          </Card>
          <Card title={<>승인 대기 <span className={`badge ${d.approvals.pending ? "badge-warn" : ""}`}>{d.approvals.pending}건</span></>}
            right={<Link className="text-accent underline" to="/approvals">승인함</Link>}>
            {d.approvals.items.length === 0 ? <Empty>대기 중인 요청이 없습니다.</Empty> : (
              <table className="tbl">
                <thead><tr><th>승인 번호</th><th>요청자</th><th>요청</th><th>요청 시각</th></tr></thead>
                <tbody>
                  {d.approvals.items.map((r) => (
                    <tr key={r.approval_no}>
                      <td><Link className="text-accent underline" to={`/approvals/${r.approval_no}`}>{r.approval_no}</Link></td>
                      <td>{r.requester_name} ({r.requester_emp_no})</td>
                      <td>{r.system_label} {r.kind}</td>
                      <td>{dt(r.requested_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
          <Card title="게이트웨이 요약(24시간)" right={<Link className="text-accent underline" to="/gateway">게이트웨이</Link>}>
            <div className="grid grid-cols-2 gap-x-4 gap-y-0.5 sm:grid-cols-3">
              {GW_LABELS.map(([k, label]) => (
                <div key={k} className="flex justify-between gap-2"><span className="text-ink-2">{label}</span><span className="font-semibold">{d.hub.gateway_24h[k] ?? 0}</span></div>
              ))}
            </div>
          </Card>
          <Card title="차단 스위치·회로 차단기">
            <Kv rows={[
              ["모델 호출", d.hub.llm_switch.enabled ? <span className="badge badge-ok">켬</span> : <span className="badge badge-bad">꺼짐</span>],
              ["파일(hub.toml)", d.hub.llm_switch.file_enabled ? "켬" : "끔(화면에서 켤 수 없음)"],
              ["화면 스위치", `${d.hub.llm_switch.screen_enabled ? "켬" : "끔"}${d.hub.llm_switch.changed_at ? ` · ${dt(d.hub.llm_switch.changed_at)}` : ""}`],
              ["회로 차단기", <><Badge name={d.hub.llm_breaker} /> <span className="text-ink-2">{d.hub.llm_breaker_detail.provider}{d.hub.llm_breaker_detail.open_until ? ` · ${dt(d.hub.llm_breaker_detail.open_until)}까지` : ""}</span></>],
              ["정지된 에이전트", d.hub.suspended_agents.length ? d.hub.suspended_agents.join(", ") : "없음"],
            ]} />
          </Card>
          <Card title="마지막 복구 시험" right={<Link className="text-accent underline" to="/ops">운영 자료</Link>}>
            {!d.last_restore_test ? <Empty>복구 시험 결과가 없습니다.</Empty> : (
              <Kv rows={[
                ["대상", d.last_restore_test.target],
                ["결과", <Badge name={d.last_restore_test.result} />],
                ["끝난 시각", dt(d.last_restore_test.ended_at)],
                ["걸린 시간", seconds(d.last_restore_test.rto_sec)],
                ["메시지", d.last_restore_test.message],
              ]} />
            )}
            <div className="mt-2 flex flex-wrap gap-1 text-[12px]">
              <span className="text-ink-2">운영 경보(24시간)</span>
              {["상", "중", "하", "정보"].map((sev) => <Badge key={sev} name={sev}>{sev} {d.alerts_24h[sev] ?? 0}</Badge>)}
            </div>
          </Card>
          <Card title="감사 무결성·앵커 수거" right={<Link className="text-accent underline" to="/audit">감사 기록</Link>}>
            <Kv rows={[
              ["마지막 무결성 검사", d.hub.last_verify ? <><Badge name={d.hub.last_verify.result} /> {dt(d.hub.last_verify.at)}</> : "아직 없음"],
              ["마지막 앵커", d.hub.last_anchor_seq ? `${d.hub.last_anchor_seq} · ${dt(d.hub.last_anchor_at)}` : "없음"],
              ["백업 서버가 가져간 앵커", d.hub.anchor_collected_upto ? `${d.hub.anchor_collected_upto}까지 · ${dt(d.hub.anchor_collected_at)}` : "없음"],
              ["한 시간 넘게 안 가져감", d.hub.anchor_uncollected_over_1h ? <span className="badge badge-bad">예</span> : "아니오"],
              ["허브 작업 실패(24시간)", d.hub.job_failure_count ? <span className="badge badge-bad">{d.hub.job_failures.map((j) => j.job).join(", ")}</span> : "없음"],
            ]} />
          </Card>
        </div>
      )}
    </div>
  );
}
