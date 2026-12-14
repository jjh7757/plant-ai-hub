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
import { Badge, Block, Empty, ErrorLine, Info, Kv, PageTitle, errText, useLoad } from "../parts/Parts";

export default function Agents() {
  const { cd } = useParams();
  return cd ? <Detail key={cd} cd={cd} /> : <List />;
}

function List() {
  const navigate = useNavigate();
  const list = useLoad(() => get<{ agents: Agent[] }>("ag/agents"), []);
  const [registering, setRegistering] = useState(false);
  const rows = list.data?.agents ?? [];
  return (
    <div>
      <PageTitle title="에이전트"><button className="btn btn-primary" onClick={() => setRegistering(true)}>에이전트 등록</button></PageTitle>
      <ErrorLine text={list.error} />
      {rows.length === 0 ? <Empty>{list.loading ? "불러오는 중..." : "등록된 에이전트가 없습니다."}</Empty> : (
        <table className="tbl">
          <thead><tr><th>이름</th><th>상태</th><th>실행 방식</th><th>사용 대상</th></tr></thead>
          <tbody>
            {rows.map((a) => (
              <tr key={a.agent_cd} className="click" onClick={() => navigate(`/agents/${a.agent_cd}`)}>
                <td className="whitespace-nowrap">{a.name}</td><td><Badge name={a.status} /></td>
                <td>{a.run_mode}{a.schedule ? `, ${a.schedule}` : ""}</td><td>{(a.install?.audience ?? a.audience).join(", ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {registering && <RegisterDialog onClose={() => setRegistering(false)} onDone={(c) => navigate(`/agents/${c}`)} />}
    </div>
  );
}

function Detail({ cd }: { cd: string }) {
  const { notify, confirm } = useDialogs();
  const { data: a, error, reload } = useLoad(() => get<AgentDetail>(`ag/agents/${encodeURIComponent(cd)}`), [cd]);
  const [installing, setInstalling] = useState(false);
  const [secret, setSecret] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  if (error) return <ErrorLine text={error} />;
  if (!a) return <Empty>불러오는 중...</Empty>;

  async function act(path: string, text: string, ok: string, danger = false) {
    if (!(await confirm(text, { ok, danger }))) return;
    setBusy(true);
    try { await post(`ag/agents/${encodeURIComponent(cd)}/${path}`); notify(`${ok}했습니다.`); await reload(); }
    catch (e) { notify(errText(e), "error"); } finally { setBusy(false); }
  }
  async function reissue() {
    if (!(await confirm(`${cd}의 비밀을 다시 발급합니다.\n옛 비밀과 그 비밀로 받은 토큰은 바로 쓸 수 없게 됩니다.`, { ok: "재발급", danger: true }))) return;
    setBusy(true);
    try { setSecret((await post<{ secret: string }>(`ag/agents/${encodeURIComponent(cd)}/secret`)).secret); await reload(); }
    catch (e) { notify(errText(e), "error"); } finally { setBusy(false); }
  }

  const st = a.status;
  return (
    <div>
      <PageTitle title={a.name} state={<Badge name={st} />}>
        {(st === "등록" || st === "설치") && <button className={`btn ${st === "등록" ? "btn-primary" : ""}`} disabled={busy} onClick={() => setInstalling(true)}>{st === "등록" ? "설치(동의)" : "허용 도구 바꾸기"}</button>}
        {st === "설치" && <button className="btn" disabled={busy} onClick={() => void act("suspend", `${cd}을(를) 정지합니다. 토큰 발급과 도구 호출이 막힙니다.`, "정지", true)}>정지</button>}
        {st === "정지" && <button className="btn" disabled={busy} onClick={() => void act("resume", `${cd}의 정지를 풉니다(지금 설치 그대로).`, "정지 풀기")}>정지 풀기</button>}
        {(st === "설치" || st === "정지") && <button className="btn" disabled={busy} onClick={() => void reissue()}>비밀 재발급</button>}
        {st !== "폐기" && <button className="btn btn-danger" disabled={busy} onClick={() => void act("retire", `${cd}을(를) 폐기합니다. 되돌릴 수 없고, 열린 대화와 토큰이 모두 끊깁니다.`, "폐기", true)}>폐기</button>}
      </PageTitle>
      <Info rows={[["실행 방식", `${a.run_mode}${a.schedule ? `, ${a.schedule}` : ""}`], ["사용 대상", (a.install?.audience ?? a.audience).join(", ")], ["버전", a.version]]} />
      {st === "등록" && a.install_history.length > 0 && <div className="gf-down">매니페스트가 바뀌었습니다. 다시 동의해야 쓸 수 있습니다.</div>}
      <div className="doc mb-8">{a.description}</div>
      <Block title="허용한 도구">
        {!a.install ? <Empty>설치하면 사용할 도구를 선택합니다.</Empty> : <div className="doc"><ul>{a.install.tools.map((t) => <li key={t}>{t}</li>)}</ul></div>}
      </Block>
      <details className="mt-8">
        <summary>상세 정보</summary>
        <div className="mt-3"><Kv rows={[
          ["코드", a.agent_cd], ["제작", a.maker], ["등록", `${a.registered_by ?? ""} ${dt(a.registered_at)}`.trim()], ["비밀 발급", dt(a.secret_issued_at)],
          ["호출 주소", a.call_url], ["모델 호출 목적", a.purpose], ["요청한 도구", a.requested_tools.join(", ")],
        ]} /></div>
        {a.install_history.length > 0 && (
          <table className="tbl mt-4">
            <thead><tr><th>설치</th><th>종료</th><th>버전</th><th>설치자</th><th>허용한 도구</th></tr></thead>
            <tbody>{a.install_history.map((h) => (
              <tr key={h.install_seq}><td className="t">{dt(h.installed_at)}</td><td className="t">{h.current ? "사용 중" : dt(h.ended_at)}</td><td>{h.version}</td><td>{h.installed_by}</td><td>{h.tools.join(", ")}</td></tr>
            ))}</tbody>
          </table>
        )}
        <pre className="pre mt-4">{pretty(a.manifest)}</pre>
      </details>
      {installing && <InstallDialog agent={a} onClose={() => setInstalling(false)}
        onDone={async (sec) => { setInstalling(false); if (sec) setSecret(sec); else notify("설치했습니다."); await reload(); }} />}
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
    <Modal title={`설치(동의): ${agent.name} ${agent.version}`} onClose={onClose} width={760}
      footer={<>
        <button className="btn" onClick={onClose}>취소</button>
        <button className="btn btn-primary" disabled={busy || audience.length === 0} onClick={() => void submit()}>허용한 도구로 설치</button>
      </>}>
      <table className="tbl mb-3">
        <thead><tr><th>허용</th><th>도구</th><th>설명</th><th>사람 대신</th><th>부르는 곳</th></tr></thead>
        <tbody>
          {agent.requested_tools.map((t) => (
            <tr key={t}>
              <td className="text-center"><input type="checkbox" aria-label={`${t} 허용`} checked={granted.includes(t)} onChange={() => setGranted(toggle(granted, t))} /></td>
              <td className="whitespace-nowrap">{t}</td><td>{info(t)?.description ?? ""}</td>
              <td>{info(t)?.need_delegation ? "예" : "아니오"}</td><td className="text-[12px]">{info(t)?.source ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="mb-1 text-[12px] font-medium">사용 대상</div>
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
      <div className="mb-3" role="alert">
        이 비밀은 지금 한 번만 보입니다. 에이전트의 <code>.env</code>에만 두십시오.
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
      <textarea className="inp font-mono" rows={16} placeholder="manifest.json 내용" value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} aria-label="매니페스트" />
      {err && <div className="mt-1 text-danger" role="alert" style={{ whiteSpace: "pre-wrap" }}>{err}</div>}
    </Modal>
  );
}
