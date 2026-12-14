// H02 대시보드(IT-OPS): 오늘 아침 점검, 승인 대기, 게이트웨이 요약(호출·차단·거른 글·주입 의심·한도), 차단 스위치,
// 마지막 복구 시험, 감사 무결성과 앵커 수거(01 7절). `GET /api/v1/sy/dashboard` 하나로 받는다.
import { get } from "@plant/ui";
import { Link } from "react-router";
import type { ApprovalRequest } from "../api";
import { dt } from "../lib/format";
import { Panel, Stat } from "../parts/Graf";
import { Badge, ErrorLine, PageTitle, Refresh, useLoad } from "../parts/Parts";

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

export default function Dashboard() {
  const { data: d, error, reload } = useLoad(() => get<Dash>("sy/dashboard"), []);
  return (
    <div>
      <PageTitle title="대시보드">
        {d && <span className="text-[12px] text-ink-2">{dt(d.as_of)}</span>}
        <Refresh onClick={() => void reload()} />
      </PageTitle>
      <ErrorLine text={error} />
      {d && <Board d={d} />}
    </div>
  );
}

/** 손이 필요한 것만 모은다. 아무 일이 없으면 빈 목록이다. */
function attention(d: Dash): { level: string; text: string; to: string }[] {
  const { hub } = d;
  const gw = (k: string) => hub.gateway_24h[k] ?? 0;
  const out: { level: string; text: string; to: string }[] = [];
  const add = (on: unknown, level: string, text: string, to: string) => { if (on) out.push({ level, text, to }); };
  add(!hub.llm_switch.enabled, "상", "모델 사용 중지", "/gateway");
  add(hub.last_verify && !["성공", "통과"].includes(hub.last_verify.result), "상", "감사 무결성 검사 실패", "/audit");
  add(hub.job_failure_count, "상", `예약 작업 실패: ${hub.job_failures.map((j) => j.job).join(", ")}`, "/ops");
  add(hub.llm_breaker !== "닫힘", "중", "모델 공급자 연결 차단", "/gateway");
  add(hub.anchor_uncollected_over_1h, "중", "감사 앵커 백업 1시간 초과", "/audit");
  add(hub.suspended_agents.length, "중", `정지된 에이전트: ${hub.suspended_agents.join(", ")}`, "/agents");
  add(gw("leak_suspect"), "중", `유출 의심으로 차단한 글 ${gw("leak_suspect")}건`, "/audit");
  add(gw("llm_suspect") + gw("suspect"), "중", `주입 의심 자료 ${gw("llm_suspect") + gw("suspect")}건`, "/audit");
  add(gw("quota_exhausted"), "중", `모델 호출 한도 초과 ${gw("quota_exhausted")}건`, "/gateway");
  return out;
}

function Board({ d }: { d: Dash }) {
  const { hub, last_restore_test: rt, briefing: br, alerts_24h: al } = d;
  const calls = hub.gateway_24h.llm_calls ?? 0, bad = calls - (hub.gateway_24h.llm_ok ?? 0);
  const todo = attention(d);
  return (
    <div className="gf-grid">
      <Stat w={6} title="긴급 경보" to="/investigations" value={String(al["상"] ?? 0)} level={al["상"] ? "상" : "정상"} sub="최근 24시간" />
      <Stat w={6} title="승인 대기" to="/approvals" value={String(d.approvals.pending)} level={d.approvals.pending ? "중" : "정상"} />
      <Stat w={6} title="모델 호출" to="/gateway" value={calls.toLocaleString("ko-KR")} sub={bad ? `실패 ${bad}건` : "최근 24시간"} />
      <Stat w={6} title="복구 시험" to="/ops" value={rt?.result ?? "미실시"} level={!rt ? "중" : rt.result === "성공" ? "정상" : "상"} sub={rt ? dt(rt.ended_at) : undefined} />

      <Panel title="허브 상태" w={12} half>
        {todo.length === 0 ? <div className="gf-none">이상이 없습니다</div> : (
          <table className="tbl"><tbody>{todo.map((x) => (
            <tr key={x.text}><td className="w-[64px]"><Badge name={x.level} /></td><td><Link className="hover:underline" to={x.to}>{x.text}</Link></td></tr>
          ))}</tbody></table>
        )}
      </Panel>
      <Panel title="승인 대기" to="/approvals" w={12} half>
        {d.approvals.items.length === 0 ? <div className="gf-none">대기 중인 요청이 없습니다</div> : (
          <table className="tbl"><tbody>{d.approvals.items.map((r) => (
            <tr key={r.approval_no}><td><Link className="hover:underline" to={`/approvals/${r.approval_no}`}>{r.system_label} {r.kind}</Link></td><td>{r.requester_name}</td><td className="t n">{dt(r.requested_at)}</td></tr>
          ))}</tbody></table>
        )}
      </Panel>
      {br && (
        <Panel title={br.is_today ? "오늘 아침 점검" : `아침 점검 ${br.brief_date}`} to={`/briefings/${br.briefing_seq}`} w={24}>
          <div className="px-1">{br.lines.filter((ln) => !ln.startsWith("모델:")).map((ln, i) => <div key={i}>{ln}</div>)}</div>
        </Panel>
      )}
    </div>
  );
}
