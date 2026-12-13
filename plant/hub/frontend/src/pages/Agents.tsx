// H04 에이전트 관리 · H05 설치(동의) (IT-OPS, 01 3절).
// - 등록: 매니페스트(JSON)를 올린다. 버전이나 요청 도구가 바뀌면 `등록`으로 돌아가 다시 동의해야 한다.
// - 설치: 요청 도구를 하나씩 확인해 허용한다(처음에는 아무것도 고르지 않은 채로 연다). 사용 대상은 줄일 수만 있다.
// - 비밀은 설치(처음)·재발급 응답에서 한 번만 보인다. 허브는 원문을 저장하지 않는다.
// 설계(01 10절)는 H04·H05를 공용 화면 틀의 기본 목록·입력으로 만들라고 했지만, 허브에는 화면 정의 API가 없어 이 화면으로 만들었다.
import { get, Modal, post, useDialogs } from "@plant/ui";
import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router";
import type { Agent, AgentDetail, ToolInfo } from "../api";
import { dt, pretty } from "../lib/format";
import { Badge, Card, Empty, ErrorLine, Kv, PageTitle, errText, useLoad } from "../parts/Parts";

export default function Agents() {
  const { cd } = useParams();
  const navigate = useNavigate();
  const list = useLoad(() => get<{ agents: Agent[] }>("ag/agents"), []);
  const [registering, setRegistering] = useState(false);
  const rows = list.data?.agents ?? [];
  return (
    <div>
      <PageTitle id="H04·H05" title="에이전트 관리">
        <button className="btn btn-primary" onClick={() => setRegistering(true)}>에이전트 등록</button>
      </PageTitle>
      <ErrorLine text={list.error} />
      <Card title={`에이전트 ${rows.length}`}>
        {rows.length === 0 ? <Empty>{list.loading ? "불러오는 중..." : "등록된 에이전트가 없습니다."}</Empty> : (
          <div className="overflow-x-auto">
            <table className="tbl">
              <thead><tr><th>코드</th><th>이름</th><th>버전</th><th>상태</th><th>실행 방식</th><th>사용 대상</th><th>허용 도구</th><th>비밀 발급</th></tr></thead>
              <tbody>
                {rows.map((a) => (
                  <tr key={a.agent_cd} className={`click ${a.agent_cd === cd ? "sel" : ""}`} onClick={() => navigate(`/agents/${a.agent_cd}`)}>
                    <td>{a.agent_cd}</td><td>{a.name}</td><td>{a.version}</td><td><Badge name={a.status} /></td>
                    <td>{a.run_mode}{a.schedule ? ` · ${a.schedule}` : ""}</td>
                    <td>{(a.install?.audience ?? a.audience).join(", ")}</td>
                    <td className="text-[12px]">{a.install ? a.install.tools.join(", ") : <span className="text-ink-2">설치 전</span>}</td>
                    <td className="whitespace-nowrap">{dt(a.secret_issued_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {cd && <Detail key={cd} cd={cd} onChanged={() => void list.reload()} />}
      {registering && <RegisterDialog onClose={() => setRegistering(false)} onDone={(c) => { setRegistering(false); void list.reload(); navigate(`/agents/${c}`); }} />}
    </div>
  );
}

function Detail({ cd, onChanged }: { cd: string; onChanged: () => void }) {
  const { notify, confirm } = useDialogs();
  const { data: a, error, reload } = useLoad(() => get<AgentDetail>(`ag/agents/${encodeURIComponent(cd)}`), [cd]);
  const [installing, setInstalling] = useState(false);
  const [secret, setSecret] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  if (error) return <div className="mt-3"><ErrorLine text={error} /></div>;
  if (!a) return <Empty>불러오는 중...</Empty>;
  const changed = async () => { await reload(); onChanged(); };

  async function act(path: string, text: string, ok: string, danger = false) {
    if (!(await confirm(text, { ok, danger }))) return;
    setBusy(true);
    try { await post(`ag/agents/${encodeURIComponent(cd)}/${path}`); notify(`${ok}했습니다.`); await changed(); }
    catch (e) { notify(errText(e), "error"); } finally { setBusy(false); }
  }
  async function reissue() {
    if (!(await confirm(`${cd}의 비밀을 다시 발급합니다.\n옛 비밀과 그 비밀로 받은 토큰은 바로 쓸 수 없게 됩니다.`, { ok: "재발급", danger: true }))) return;
    setBusy(true);
    try { setSecret((await post<{ secret: string }>(`ag/agents/${encodeURIComponent(cd)}/secret`)).secret); await changed(); }
    catch (e) { notify(errText(e), "error"); } finally { setBusy(false); }
  }

  const st = a.status;
  return (
    <div className="mt-3 grid grid-cols-1 gap-3 xl:grid-cols-2">
      <Card title={<>{a.name} <Badge name={st} /></>} right={<>
        {(st === "등록" || st === "설치") && <button className="btn btn-primary" disabled={busy} onClick={() => setInstalling(true)}>{st === "등록" ? "설치(동의)" : "허용 도구 다시 정하기"}</button>}
        {st === "설치" && <button className="btn" disabled={busy} onClick={() => void act("suspend", `${cd}을(를) 정지합니다. 토큰 발급과 도구 호출이 막힙니다.`, "정지", true)}>정지</button>}
        {st === "정지" && <button className="btn" disabled={busy} onClick={() => void act("resume", `${cd}의 정지를 풉니다(지금 설치 그대로).`, "정지 풀기")}>정지 풀기</button>}
        {(st === "설치" || st === "정지") && <button className="btn" disabled={busy} onClick={() => void reissue()}>비밀 재발급</button>}
        {st !== "폐기" && <button className="btn btn-danger" disabled={busy} onClick={() => void act("retire", `${cd}을(를) 폐기합니다. 되돌릴 수 없고, 열린 대화와 토큰이 모두 끊깁니다.`, "폐기", true)}>폐기</button>}
      </>}>
        <Kv rows={[
          ["코드", a.agent_cd], ["설명", a.description], ["버전", a.version], ["만든 곳", a.maker],
          ["실행 방식", `${a.run_mode}${a.schedule ? ` · ${a.schedule}` : ""}`], ["모델 호출 목적", a.purpose], ["호출 주소", a.call_url],
          ["요청 도구", a.requested_tools.join(", ")], ["사용 대상(매니페스트)", a.audience.join(", ")],
          ["등록", `${a.registered_by ?? ""} · ${dt(a.registered_at)}`], ["비밀 발급", dt(a.secret_issued_at, true)],
        ]} />
        {st === "등록" && a.install_history.length > 0 && <div className="mt-2"><span className="badge badge-warn">매니페스트가 바뀌어 다시 동의해야 합니다</span></div>}
      </Card>
      <Card title="설치 기록">
        {a.install_history.length === 0 ? <Empty>아직 설치하지 않았습니다.</Empty> : (
          <table className="tbl">
            <thead><tr><th>시각</th><th>설치자</th><th>버전</th><th>허용 도구</th><th>사용 대상</th><th>지금</th></tr></thead>
            <tbody>
              {a.install_history.map((h) => (
                <tr key={h.install_seq}>
                  <td className="whitespace-nowrap">{dt(h.installed_at)}</td><td>{h.installed_by}</td><td>{h.version}</td>
                  <td className="text-[12px]">{h.tools.join(", ")}</td><td>{h.audience.join(", ")}</td>
                  <td>{h.current ? <span className="badge badge-ok">지금</span> : <span className="text-[12px] text-ink-2">끝 {dt(h.ended_at)}</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <details className="mt-2"><summary className="cursor-pointer text-ink-2">올린 매니페스트</summary><pre className="pre">{pretty(a.manifest)}</pre></details>
      </Card>
      {installing && <InstallDialog agent={a} onClose={() => setInstalling(false)}
        onDone={async (sec) => { setInstalling(false); if (sec) setSecret(sec); else notify("설치했습니다."); await changed(); }} />}
      {secret && <SecretDialog agentCd={cd} secret={secret} onClose={() => setSecret(null)} />}
    </div>
  );
}

/** H05: 요청 도구를 하나씩 확인해 허용한다. 처음에는 하나도 고르지 않는다(확인한 것만 체크). */
function InstallDialog({ agent, onClose, onDone }: { agent: AgentDetail; onClose: () => void; onDone: (secret: string | null) => void }) {
  const [tools, setTools] = useState<ToolInfo[]>([]);
  const [granted, setGranted] = useState<string[]>([]);
  const [audience, setAudience] = useState<string[]>(agent.install?.audience ?? agent.audience);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { get<{ tools: ToolInfo[] }>("ag/tools").then((r) => setTools(r.tools)).catch((e) => setErr(errText(e))); }, []);
  const info = (t: string) => tools.find((x) => x.tool_cd === t);
  const toggle = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

  async function submit() {
    setBusy(true); setErr("");
    try { onDone((await post<{ secret: string | null }>(`ag/agents/${encodeURIComponent(agent.agent_cd)}/install`, { tools: granted, audience })).secret); }
    catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  }
  return (
    <Modal title={`설치(동의): ${agent.name} ${agent.version}`} onClose={onClose} width={640}
      footer={<>
        <button className="btn" onClick={onClose}>취소</button>
        <button className="btn btn-primary" disabled={busy || audience.length === 0} onClick={() => void submit()}>허용한 도구로 설치</button>
      </>}>
      <p className="mb-2 text-ink-2">요청 도구를 하나씩 읽고 허용할 것만 고르십시오. 고르지 않은 도구는 에이전트가 부를 수 없습니다. 설치 기록과 감사 기록(설치)이 남습니다.</p>
      <table className="tbl mb-3">
        <thead><tr><th>허용</th><th>도구</th><th>설명</th><th>위임 필요</th><th>부르는 곳</th></tr></thead>
        <tbody>
          {agent.requested_tools.map((t) => (
            <tr key={t}>
              <td className="text-center"><input type="checkbox" aria-label={`${t} 허용`} checked={granted.includes(t)} onChange={() => setGranted(toggle(granted, t))} /></td>
              <td className="whitespace-nowrap">{t}</td><td>{info(t)?.description ?? ""}</td>
              <td>{info(t)?.need_delegation ? "예(사람 대신)" : "아니오"}</td><td className="text-[12px]">{info(t)?.source ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="mb-1 font-semibold">사용 대상(매니페스트 안에서 줄일 수만 있음)</div>
      <div className="flex flex-wrap gap-3">
        {agent.audience.map((g) => (
          <label key={g} className="flex items-center gap-1"><input type="checkbox" checked={audience.includes(g)} onChange={() => setAudience(toggle(audience, g))} />{g}</label>
        ))}
      </div>
      <ErrorLine text={err} />
    </Modal>
  );
}

/** 에이전트 비밀: 이 창에서 한 번만 보인다. */
function SecretDialog({ agentCd, secret, onClose }: { agentCd: string; secret: string; onClose: () => void }) {
  const { confirm } = useDialogs();
  const [copied, setCopied] = useState(false);
  async function close() {
    if (!copied && !(await confirm("비밀을 복사하지 않았습니다. 창을 닫으면 다시 볼 수 없고, 재발급해야 합니다. 닫을까요?", { ok: "닫기", danger: true }))) return;
    onClose();
  }
  async function copy() {
    try { await navigator.clipboard.writeText(secret); setCopied(true); } catch { setCopied(false); }
  }
  return (
    <Modal title={`${agentCd} 에이전트 비밀`} onClose={() => void close()} width={560}
      footer={<><button className="btn" onClick={() => void copy()}>{copied ? "복사했습니다" : "복사"}</button><button className="btn btn-primary" onClick={() => void close()}>닫기</button></>}>
      <div className="mb-2 border border-line-soft bg-danger-soft p-2 text-danger" role="alert">
        이 비밀은 지금 한 번만 보입니다. 허브는 원문을 저장하지 않습니다. 에이전트의 <code>.env</code>에만 두고, 메일·메신저·문서에 붙여 넣지 마십시오.
      </div>
      <input className="inp font-mono" readOnly value={secret} onFocus={(e) => e.currentTarget.select()} aria-label="에이전트 비밀" />
    </Modal>
  );
}

function RegisterDialog({ onClose, onDone }: { onClose: () => void; onDone: (cd: string) => void }) {
  const { notify } = useDialogs();
  const [text, setText] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit() {
    let manifest: unknown;
    try { manifest = JSON.parse(text); } catch { setErr("JSON 형식이 아닙니다."); return; }
    setBusy(true); setErr("");
    try {
      const r = await post<Agent & { reconsent_required: boolean }>("ag/agents", { manifest });
      notify(r.reconsent_required ? `${r.agent_cd}: 버전·요청 도구가 바뀌어 다시 설치(동의)해야 합니다.` : `${r.agent_cd}을(를) 등록했습니다. 설치(동의)해야 쓸 수 있습니다.`);
      onDone(r.agent_cd);
    } catch (e) {
      const problems = (e as { body?: { problems?: string[] } }).body?.problems;
      setErr(problems?.length ? problems.join("\n") : errText(e));
    } finally { setBusy(false); }
  }
  return (
    <Modal title="에이전트 등록(매니페스트)" onClose={onClose} width={620}
      footer={<><button className="btn" onClick={onClose}>취소</button><button className="btn btn-primary" disabled={busy || !text.trim()} onClick={() => void submit()}>등록</button></>}>
      <p className="mb-2 text-ink-2">에이전트의 <code>manifest.json</code> 내용을 붙여 넣으십시오. 칸: agent_cd, name, version, maker, call_url, tools[], purpose, run_mode(일정·대화·경보), schedule, audience[].</p>
      <textarea className="inp font-mono" rows={14} value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} aria-label="매니페스트" />
      {err && <div className="mt-1 text-danger" role="alert" style={{ whiteSpace: "pre-wrap" }}>{err}</div>}
    </Modal>
  );
}
