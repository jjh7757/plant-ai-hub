// H06 게이트웨이(IT-OPS): 경로 규칙(보기), 한도, 차단 스위치, 회로 차단기 상태, 모델 설정(보기) (01 4.3~4.5절).
// 04 6.4절: 사외·사내 두 공급자 카드, 목적별 경로 방식, 24시간 호출의 사외/사내 구분을 더했다(기존 칸은 그대로).
// 차단 스위치는 파일(hub.toml)과 화면 둘 다 켬이어야 켜진다. 파일에서 끈 것은 화면에서 켤 수 없다(409 switch_locked_by_file).
// 경로 규칙을 강화하는 입력은 만들지 않았다(지금은 hub.toml [lg.route_rules]로만 바뀐다).
import { get, post, useDialogs } from "@plant/ui";
import { useState } from "react";
import { Link } from "react-router";
import type { LgStatus } from "../api";
import { dt, pretty } from "../lib/format";
import { Badge, Card, ErrorLine, Kv, PageTitle, errText, useLoad } from "../parts/Parts";

const UNUSABLE: Record<string, string> = {
  local_disabled: "hub.toml [lg.local] enabled가 꺼져 있음", local_breaker_open: "사내 차단기가 열려 있음",
};
const MODE_NOTE: Record<string, string> = {
  external: "항상 사외", local: "항상 사내(못 쓰면 거절)", auto: "대외비 자료가 있거나 사외 차단기가 열리면 사내",
};

interface Rules { rules: Record<string, unknown>; source: string; lines: string[] }

const CALLS: [string, string][] = [
  ["total", "전체"], ["ok", "성공"], ["provider_fail", "공급자 실패"], ["provider_error", "공급자 오류"], ["disabled", "차단 스위치로 거절"],
  ["breaker_open", "차단기로 거절"], ["quota_exceeded", "한도 초과"], ["leak_suspect", "거른 글(leak_suspect)"],
];

export default function Gateway() {
  const { notify, confirm } = useDialogs();
  const st = useLoad(() => get<LgStatus>("lg/status"), []);
  const rules = useLoad(() => get<Rules>("lg/rules"), []);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const d = st.data;

  async function flip(enabled: boolean) {
    const text = enabled ? "모델 호출을 다시 켭니다." : "모델 호출을 모두 막습니다. 에이전트는 모델 없이(대체 경로) 결과를 만듭니다.";
    if (!(await confirm(`${text}\n감사 기록(스위치)에 남습니다.${reason ? `\n사유: ${reason}` : ""}`, { ok: enabled ? "켜기" : "끄기", danger: !enabled }))) return;
    setBusy(true);
    try { await post("lg/switch", { enabled, reason: reason || undefined }); setReason(""); notify(enabled ? "켰습니다." : "껐습니다."); await st.reload(); }
    catch (e) { notify(errText(e), "error"); } finally { setBusy(false); }
  }

  return (
    <div>
      <PageTitle id="H06" title="게이트웨이"><button className="btn" onClick={() => { void st.reload(); void rules.reload(); }}>새로 고침</button></PageTitle>
      <ErrorLine text={st.error || rules.error} />
      {d && (
        <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
          <Card title="차단 스위치">
            <Kv rows={[
              ["지금", d.switch.enabled ? <span className="badge badge-ok">켬: 모델 호출 가능</span> : <span className="badge badge-bad">꺼짐: 모델 호출 막힘</span>],
              ["파일(hub.toml lg.enabled)", d.switch.file_enabled ? "켬" : "끔(파일을 고치고 허브를 다시 띄워야 켤 수 있음)"],
              ["화면 스위치", d.switch.screen_enabled ? "켬" : "끔"],
              ["바꾼 사람·시각", d.switch.changed_by ? `${d.switch.changed_by} · ${dt(d.switch.changed_at)}` : ""],
              ["사유", d.switch.reason],
            ]} />
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              <input className="inp max-w-[320px]" placeholder="사유(선택, 200자)" maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} />
              {d.switch.screen_enabled
                ? <button className="btn btn-danger" disabled={busy} onClick={() => void flip(false)}>끄기</button>
                : <button className="btn btn-primary" disabled={busy || !d.switch.file_enabled} onClick={() => void flip(true)}>켜기</button>}
            </div>
          </Card>
          <Card title="회로 차단기">
            <Kv rows={[
              ["상태", <Badge name={d.breaker.state} />], ["공급자", d.breaker.provider], ["바뀐 시각", dt(d.breaker.changed_at, true)],
              ["열림 끝", dt(d.breaker.open_until, true)],
            ]} />
            {d.breaker.stats && <details className="mt-2"><summary className="cursor-pointer text-ink-2">창 통계</summary><pre className="pre">{pretty(d.breaker.stats)}</pre></details>}
            <div className="mt-1 text-[12px] text-ink-2">5분 동안 10건 이상 부르고 절반 넘게 실패하면 10분 동안 열립니다(hub.toml [lg.breaker]).</div>
          </Card>
          <Card title="모델 호출(24시간)">
            <div className="grid grid-cols-2 gap-x-4 gap-y-0.5">
              {CALLS.map(([k, label]) => <div key={k} className="flex justify-between"><span className="text-ink-2">{label}</span><b>{d.calls_24h[k] ?? 0}</b></div>)}
            </div>
          </Card>
          <Card title="공급자 두 곳(사외·사내)" className="xl:col-span-2" right={<Link className="text-accent underline" to="/models">사내 모델</Link>}>
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
              <div>
                <div className="mb-1 font-semibold">사외 공급자 <Badge name={d.breakers.external.state} /></div>
                <Kv rows={[
                  ["공급자", d.model.provider], ["모델 ID", d.model.model_id], ["차단기 키", d.breakers.external.provider],
                  ["차단기 바뀐 시각", dt(d.breakers.external.changed_at, true)], ["열림 끝", dt(d.breakers.external.open_until, true)],
                ]} />
              </div>
              <div>
                <div className="mb-1 font-semibold">
                  사내 공급자 <Badge name={d.breakers.local.state} /> {d.local.usable ? <span className="badge badge-ok">사용 가능</span> : <span className="badge badge-bad">사용 못 함</span>}
                </div>
                <Kv rows={[
                  ["사내 경로(hub.toml)", d.local.enabled ? `켬 (${d.local.provider})` : "끔"],
                  ["model_cd", d.local.model_cd], ["반입 기록 상태", d.local.model_status ? <Badge key="s" name={d.local.model_status} /> : "기록 없음"],
                  ["못 쓰는 이유", d.local.usable ? "" : <span key="u">{d.local.unusable_reason ?? ""}{UNUSABLE[d.local.unusable_reason ?? ""] ? `: ${UNUSABLE[d.local.unusable_reason ?? ""]}` : ""}</span>],
                  ["본문을 허용하는 목적", d.local.full_text_purposes.join(" · ") || "없음"],
                  ["차단기 바뀐 시각", dt(d.breakers.local.changed_at, true)], ["열림 끝", dt(d.breakers.local.open_until, true)],
                ]} />
              </div>
            </div>
            <div className="mt-1 text-[12px] text-ink-2">차단기는 공급자마다 따로 셉니다. 사내 호출이 실패해도 사외로 바꿔 보내지 않습니다(04 3.1절).</div>
          </Card>
          <Card title="목적별 경로 방식">
            <table className="tbl">
              <thead><tr><th>목적</th><th>방식</th></tr></thead>
              <tbody>{Object.entries(d.routing).map(([p, m]) => <tr key={p}><td>{p}</td><td><span className="badge">{m}</span> <span className="text-[12px] text-ink-2">{MODE_NOTE[m] ?? ""}</span></td></tr>)}</tbody>
            </table>
            <div className="mt-1 text-[12px] text-ink-2">hub.toml [lg.routing]에서만 바뀝니다.</div>
          </Card>
          <Card title="모델 호출(24시간): 사외·사내">
            <table className="tbl">
              <thead><tr><th>구분</th><th>전체</th><th>성공</th><th>공급자 실패</th><th>공급자 오류</th><th>거절</th></tr></thead>
              <tbody>
                {["사외", "사내"].map((t) => {
                  const c = d.calls_24h_by_tier[t];
                  return <tr key={t}><td>{t}</td><td>{c?.total ?? 0}</td><td>{c?.ok ?? 0}</td><td>{c?.provider_fail ?? 0}</td><td>{c?.provider_error ?? 0}</td><td>{c?.refused ?? 0}</td></tr>;
                })}
              </tbody>
            </table>
          </Card>
          <Card title="모델 설정(보기)" right={<span className="text-[12px] text-ink-2">hub.toml에서만 바뀝니다</span>}>
            <Kv rows={[
              ["공급자", d.model.provider], ["리전", d.model.region], ["모델 ID", d.model.model_id], ["엔드포인트", d.model.endpoint],
              ["생각 기능", d.model.thinking], ["목적별 최대 토큰", Object.entries(d.model.max_tokens).map(([k, v]) => `${k} ${v}`).join(" · ")],
            ]} />
          </Card>
          <Card title="에이전트별 한도와 오늘 사용량" className="xl:col-span-2">
            <table className="tbl">
              <thead><tr><th>에이전트</th><th>목적</th><th>호출</th><th>입력 토큰</th><th>출력 토큰</th><th>직원별 시간당 턴</th></tr></thead>
              <tbody>
                {d.agents.map((a) => (
                  <tr key={a.agent_cd}>
                    <td>{a.agent_cd}</td><td>{a.purpose}</td>
                    <td>{a.today.calls ?? 0} / {a.limits.calls}</td>
                    <td>{a.today.in_tokens ?? 0} / {a.limits.in_tokens}</td>
                    <td>{a.today.out_tokens ?? 0} / {a.limits.out_tokens}</td>
                    <td>{a.limits.turns_per_hour}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="mt-1 text-[12px] text-ink-2">한도 값은 환경설정(LG_CALLS·LG_IN·LG_OUT·HD_TURNS_PER_HOUR)입니다. 바꾸는 화면은 아직 없습니다.</div>
          </Card>
          {rules.data && (
            <Card title="경로 규칙(보기)" className="xl:col-span-2" right={<span className="text-[12px] text-ink-2">출처: {rules.data.source}</span>}>
              <ul className="m-0 list-disc pl-5">{rules.data.lines.map((ln) => <li key={ln}>{ln}</li>)}</ul>
              <details className="mt-2"><summary className="cursor-pointer text-ink-2">규칙 값</summary><pre className="pre">{pretty(rules.data.rules)}</pre></details>
            </Card>
          )}
        </div>
      )}
    </div>
  );
}
