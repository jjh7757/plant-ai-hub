// H06 게이트웨이(IT-OPS): 경로 규칙(보기), 한도, 차단 스위치, 회로 차단기 상태, 모델 설정(보기) (01 4.3~4.5절).
// 04 6.4절: 사외·사내 두 공급자 카드, 목적별 경로 방식, 24시간 호출의 사외/사내 구분을 더했다(기존 칸은 그대로).
// 차단 스위치는 파일(hub.toml)과 화면 둘 다 켬이어야 켜진다. 파일에서 끈 것은 화면에서 켤 수 없다(409 switch_locked_by_file).
// 경로 규칙을 강화하는 입력은 만들지 않았다(지금은 hub.toml [lg.route_rules]로만 바뀐다).
import { get, post, useDialogs } from "@plant/ui";
import { useState } from "react";
import type { LgStatus } from "../api";
import { Badge, Block, ErrorLine, Kv, PageTitle, Refresh, Tabs, errText, useLoad } from "../parts/Parts";

const UNUSABLE: Record<string, string> = { local_disabled: "중지", local_breaker_open: "연결 차단" };
const MODE: Record<string, string> = { external: "사외", local: "사내", auto: "자동(대외비는 사내)" };

interface Rules { rules: Record<string, unknown>; source: string; lines: string[] }

export default function Gateway() {
  const { notify, confirm } = useDialogs();
  const st = useLoad(() => get<LgStatus>("lg/status"), []);
  const rules = useLoad(() => get<Rules>("lg/rules"), []);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<"now" | "config">("now");
  const d = st.data;

  async function flip(enabled: boolean) {
    const text = enabled ? "모델 사용을 재개합니다." : "모든 모델 호출을 중지합니다. 에이전트는 모델 없이 결과를 작성합니다.";
    if (!(await confirm(`${text}${reason ? `\n사유: ${reason}` : ""}`, { ok: enabled ? "재개" : "중지", danger: !enabled }))) return;
    setBusy(true);
    try { await post("lg/switch", { enabled, reason: reason || undefined }); setReason(""); notify(enabled ? "재개했습니다." : "중지했습니다."); await st.reload(); }
    catch (e) { notify(errText(e), "error"); } finally { setBusy(false); }
  }

  return (
    <div>
      <PageTitle title="게이트웨이" state={d && <Badge name={d.switch.enabled ? "켬" : "꺼짐"}>{d.switch.enabled ? "사용" : "중지"}</Badge>}>
        <Refresh onClick={() => { void st.reload(); void rules.reload(); }} />
      </PageTitle>
      <Tabs items={[{ key: "now", label: "현황" }, { key: "config", label: "설정" }]} on={tab} onPick={setTab} />
      <ErrorLine text={st.error || rules.error} />
      {d && tab === "now" && (
        <>
          <Block title="공급자" right={<span className="text-[12px] text-ink-2">최근 24시간</span>}>
            <table className="tbl">
              <thead><tr><th>구분</th><th>상태</th><th>모델</th><th className="n">호출</th><th className="n">실패</th><th className="n">거절</th></tr></thead>
              <tbody>{([["사외", d.breakers.external, d.model.model_id], ["사내", d.breakers.local, d.local.model_cd]] as const).map(([name, b, model]) => {
                const c = d.calls_24h_by_tier[name];
                const off = name === "사내" && !d.local.usable;
                return (
                  <tr key={name}>
                    <td>{name}</td><td>{off ? <Badge name="정보">{UNUSABLE[d.local.unusable_reason ?? ""] ?? "사용 불가"}</Badge> : <Badge name={b.state} />}</td>
                    <td>{model}{name === "사외" && d.model.cross_region && <span className="ml-2"><Badge name="정보">시연 전용 · 추론이 서울 밖에서 될 수 있음</Badge></span>}</td>
                    <td className="n">{c?.total ?? 0}</td><td className="n">{(c?.provider_fail ?? 0) + (c?.provider_error ?? 0)}</td><td className="n">{c?.refused ?? 0}</td>
                  </tr>
                );
              })}</tbody>
            </table>
          </Block>
          <Block title="에이전트별 사용량" right={<span className="text-[12px] text-ink-2">오늘</span>}>
            <table className="tbl">
              <thead><tr><th>에이전트</th><th className="n">호출</th><th className="n">입력 토큰</th><th className="n">출력 토큰</th></tr></thead>
              <tbody>{d.agents.map((a) => (
                <tr key={a.agent_cd}>
                  <td>{a.agent_cd}</td>
                  {(["calls", "in_tokens", "out_tokens"] as const).map((k) => <td key={k} className="n">{(a.today[k] ?? 0).toLocaleString("ko-KR")} <span className="text-ink-2">/ {(a.limits[k] ?? 0).toLocaleString("ko-KR")}</span></td>)}
                </tr>
              ))}</tbody>
            </table>
          </Block>
          <Block title={d.switch.screen_enabled ? "모델 사용 중지" : "모델 사용 재개"}>
            <div className="flex flex-wrap items-center gap-2">
              <input className="inp w-[320px]!" placeholder="사유" aria-label="사유" maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} />
              {d.switch.screen_enabled
                ? <button className="btn btn-danger" disabled={busy} onClick={() => void flip(false)}>중지</button>
                : <button className="btn btn-primary" disabled={busy || !d.switch.file_enabled} onClick={() => void flip(true)}>재개</button>}
            </div>
            {!d.switch.file_enabled && <div className="mt-2 text-[13px] text-ink-2">hub.toml에서 중지한 상태입니다. 파일을 수정해야 재개할 수 있습니다.</div>}
          </Block>
        </>
      )}
      {d && tab === "config" && (
        <>
          <Block title="목적별 경로">
            <table className="tbl">
              <thead><tr><th>목적</th><th>경로</th><th className="n">최대 토큰</th></tr></thead>
              <tbody>{Object.entries(d.routing).map(([p, m]) => <tr key={p}><td>{p}</td><td>{MODE[m] ?? m}</td><td className="n">{d.model.max_tokens[p] ?? ""}</td></tr>)}</tbody>
            </table>
          </Block>
          <Block title="연결">
            <Kv rows={[["사외 공급자", `${d.model.provider} ${d.model.region}`], ["엔드포인트", d.model.endpoint], ["사내 공급자", d.local.provider], ["사내 모델 반입", d.local.model_status ?? "미등록"]]} />
          </Block>
          {rules.data && (
            <Block title="자료 전송 규칙"><div className="doc"><ul>{rules.data.lines.map((ln) => <li key={ln}>{ln}</li>)}</ul></div></Block>
          )}
        </>
      )}
    </div>
  );
}
