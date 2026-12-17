// H10 헬프데스크(EMP·EXT, IT-OPS 본인): 대화창, 확인 버튼과 인증번호, 내 승인 건 진행 상황 (01 5.2절, 02 5절).
// - 답은 에이전트가 따로 올린다(`/agent/v1/conversations/{id}/reply`). 그래서 보낸 뒤 잠시 대화를 다시 읽는다.
// - 확인 버튼은 허브가 그린다(`turns[].button`). 에이전트의 글("네")로는 요청이 성립하지 않는다:
//   [버튼] → 메일 인증번호 → 허브가 ERP 재직·계정 상태를 다시 보고 승인 건을 만든다. 승인은 IT 운영 담당이 한다.
// - 비밀번호·인증번호는 대화창에 쓰지 않는다. 쓰면 허브가 저장 전에 가린다.
import { ApiError, get, post, useDialogs } from "@plant/ui";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router";
import type { ApprovalRequest, Conversation, ConversationRow, Turn, TurnButton } from "../api";
import { dt } from "../lib/format";
import { Badge, Block, Empty, ErrorLine, PageTitle, Refresh, errText, useLoad } from "../parts/Parts";

const POLL_MS = 2000;
const POLL_TRIES = 15; // 30초

export default function Helpdesk() {
  const { cid } = useParams();
  const navigate = useNavigate();
  const { notify } = useDialogs();
  const agents = useLoad(() => get<{ agents: { agent_cd: string; name: string; description: string | null }[] }>("hd/agents"), []);
  const convs = useLoad(() => get<{ conversations: ConversationRow[] }>("hd/conversations"), []);
  const reqs = useLoad(() => get<{ requests: ApprovalRequest[] }>("hd/requests"), []);

  async function start(agentCd: string) {
    try {
      const r = await post<{ conversation_id: number }>("hd/conversations", { agent_cd: agentCd });
      await convs.reload();
      navigate(`/helpdesk/${r.conversation_id}`);
    } catch (e) { notify(errText(e), "error"); }
  }
  const list = agents.data?.agents ?? [];
  const current = cid ? Number(cid) : null;
  // 주소에 대화 번호가 없으면 가장 최근 대화를 연다(목록은 대화 번호 내림차순이다)
  const latest = convs.data?.conversations[0]?.conversation_id;
  useEffect(() => {
    if (!cid && latest != null) navigate(`/helpdesk/${latest}`, { replace: true });
  }, [cid, latest, navigate]);
  return (
    <div>
      <PageTitle title="헬프데스크">
        {list.map((a) => <button key={a.agent_cd} className="btn btn-primary" onClick={() => void start(a.agent_cd)}>{list.length > 1 ? `${a.name} 새 대화` : "새 대화"}</button>)}
      </PageTitle>
      <ErrorLine text={agents.error} />
      {agents.data && list.length === 0 && <div className="mb-2 text-ink-2">쓸 수 있는 헬프데스크가 없습니다. IT 운영 담당에게 문의하십시오.</div>}
      <div className="grid grid-cols-1 items-start gap-8 xl:grid-cols-[200px_minmax(0,1fr)_280px]">
        <Block title="내 대화">
          {(convs.data?.conversations ?? []).length === 0 ? <Empty>대화가 없습니다.</Empty> : (
            <ul className="m-0 list-none p-0">
              {convs.data!.conversations.map((c) => (
                <li key={c.conversation_id}>
                  <button className={`mb-0.5 block w-full cursor-pointer rounded-[6px] px-2 py-1.5 text-left ${c.conversation_id === current ? "bg-accent-soft" : "hover:bg-head"}`}
                    onClick={() => navigate(`/helpdesk/${c.conversation_id}`)}>
                    <div>대화 {c.conversation_id}{c.ended_at && <span className="text-ink-2"> 종료</span>}</div>
                    <div className="text-[12px] text-ink-2">{dt(c.last_at ?? c.started_at)}</div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Block>
        {current ? <Chat key={current} cid={current} onChanged={() => { void convs.reload(); void reqs.reload(); }} />
          : convs.data && latest == null ? <Intro agents={list} onStart={(cd) => void start(cd)} />
          : <Empty>대화를 불러오는 중입니다.</Empty>}
        <MyRequests rows={reqs.data?.requests ?? []} error={reqs.error} reload={reqs.reload} />
      </div>
    </div>
  );
}

/** 대화가 하나도 없을 때 가운데 칸: 무엇을 물을 수 있고 어떻게 처리되는지. 에이전트(helpdesk)의 실제 처리 범위만 적는다. */
function Intro({ agents, onStart }: { agents: { agent_cd: string; name: string; description: string | null }[]; onStart: (agentCd: string) => void }) {
  const a = agents[0];
  return (
    <Block title={a?.name ?? "헬프데스크"}>
      {a?.description && <p className="mt-0 text-ink-2">{a.description}</p>}
      <div className="mb-1 font-semibold">물어볼 수 있는 일</div>
      <ul className="mb-3 mt-0 pl-5">
        <li>ERP, PMS, MES, 그룹웨어 계정이 잠겼을 때 잠금 해제를 요청합니다.</li>
        <li>비밀번호를 잊었을 때 재설정을 요청합니다.</li>
        <li>계정의 권한(그룹)이 궁금할 때 현재 상태를 안내받습니다.</li>
        <li>화면 오류나 연동 오류는 IT 운영 담당에게 전달합니다.</li>
      </ul>
      <div className="mb-1 font-semibold">처리 방식</div>
      <ol className="mb-3 mt-0 pl-5">
        <li>증상을 말씀하시면 에이전트가 본인 계정 상태를 확인하고 요청 버튼을 보여 줍니다.</li>
        <li>버튼을 누르면 등록된 메일로 인증번호가 갑니다. 인증번호를 입력하면 승인 요청이 만들어집니다.</li>
        <li>IT 운영 담당이 근거를 확인하고 승인하면 허브가 처리합니다.</li>
        <li>처리 결과는 이 대화에 남고, 오른쪽 내 요청에서도 볼 수 있습니다.</li>
      </ol>
      <div className="mb-3 text-[12px] text-ink-2">본인 계정만 다룰 수 있고, 비밀번호와 인증번호는 대화창에 쓰지 않습니다.</div>
      {a && <button className="btn btn-primary" onClick={() => onStart(a.agent_cd)}>새 대화</button>}
    </Block>
  );
}

function Chat({ cid, onChanged }: { cid: number; onChanged: () => void }) {
  const { notify, confirm } = useDialogs();
  const [conv, setConv] = useState<Conversation | null>(null);
  const [error, setError] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [waiting, setWaiting] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);
  const live = useRef(true);

  const load = useCallback(async () => {
    try { const c = await get<Conversation>(`hd/conversations/${cid}`); if (live.current) { setConv(c); setError(""); } return c; }
    catch (e) { if (live.current) setError(errText(e)); return null; }
  }, [cid]);
  useEffect(() => { live.current = true; void load(); return () => { live.current = false; }; }, [load]);
  useEffect(() => { endRef.current?.scrollIntoView({ block: "end" }); }, [conv?.turns.length]);

  /** 내 턴 뒤에 에이전트(또는 허브) 턴이 올 때까지 잠시 다시 읽는다. */
  async function waitReply(myTurn: number) {
    setWaiting(true);
    for (let i = 0; i < POLL_TRIES && live.current; i++) {
      await new Promise((r) => setTimeout(r, POLL_MS));
      const c = await load();
      if (c?.turns.some((t) => t.turn_id > myTurn && t.speaker !== "직원")) break;
    }
    if (live.current) setWaiting(false);
    onChanged();
  }

  async function send(e: FormEvent) {
    e.preventDefault();
    const body = text.trim();
    if (!body) return;
    setBusy(true);
    try {
      const r = await post<{ turn_id: number; masked: boolean; delivered: boolean }>(`hd/conversations/${cid}/messages`, { text: body });
      setText("");
      if (r.masked) notify("비밀번호·인증번호로 보이는 글을 가렸습니다. 대화창에 비밀번호를 쓰지 마십시오.", "error");
      await load();
      if (!r.delivered) notify("에이전트에 전달하지 못했습니다. 잠시 뒤 다시 보내십시오.", "error");
      else void waitReply(r.turn_id);
    } catch (x) { notify(errText(x), "error"); } finally { setBusy(false); }
  }
  async function close() {
    if (!(await confirm("대화를 끝냅니다. 끝낸 대화에는 더 쓸 수 없습니다.", { ok: "끝내기" }))) return;
    try { await post(`hd/conversations/${cid}/close`); await load(); onChanged(); } catch (x) { notify(errText(x), "error"); }
  }

  const ended = !!conv?.ended_at;
  return (
    <Block title={`대화 ${cid}`} right={!ended && <button className="btn" onClick={() => void close()}>대화 종료</button>}>
      <ErrorLine text={error} />
      <div className="mb-3 flex max-h-[60vh] min-h-[280px] flex-col gap-4 overflow-y-auto border-y border-line-soft py-4">
        {(conv?.turns ?? []).map((t) => <TurnView key={t.turn_id} t={t} onChanged={async () => { await load(); onChanged(); }} />)}
        {waiting && <div className="text-[12px] text-ink-2">답을 기다리는 중...</div>}
        <div ref={endRef} />
      </div>
      {ended ? <div className="text-ink-2">끝난 대화입니다. 새 대화를 시작하십시오.</div> : (
        <form className="flex items-end gap-2" onSubmit={send}>
          <textarea className="inp flex-1" rows={2} maxLength={2000} aria-label="보낼 글" value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); e.currentTarget.form?.requestSubmit(); } }} />
          <button className="btn btn-primary self-end" disabled={busy || !text.trim()}>보내기</button>
        </form>
      )}
      {!ended && <div className="mt-1 text-[12px] text-ink-2">비밀번호와 인증번호는 쓰지 마십시오.</div>}
    </Block>
  );
}

function TurnView({ t, onChanged }: { t: Turn; onChanged: () => Promise<void> }) {
  const mine = t.speaker === "직원";
  const hub = t.speaker === "허브";
  return (
    <div className={`flex ${mine ? "justify-end" : "justify-start"}`}>
      <div className={`max-w-[80%] ${mine ? "rounded-[10px] bg-head px-3 py-2" : hub ? "text-ink-2" : ""}`}>
        <div className="mb-0.5 text-[12px] text-ink-2">{t.speaker === "에이전트" ? "헬프데스크 에이전트" : t.speaker === "허브" ? "허브 알림" : "나"} {dt(t.created_at)}
          {t.masked && <span className="badge badge-warn ml-1">비공개 처리</span>}</div>
        <div style={{ whiteSpace: "pre-wrap" }}>{t.text}</div>
        {t.button && <ConfirmButton b={t.button} onChanged={onChanged} />}
      </div>
    </div>
  );
}

/** 허브가 그린 확인 버튼: [요청] → 메일 인증번호 → 승인 건. */
function ConfirmButton({ b, onChanged }: { b: TurnButton; onChanged: () => Promise<void> }) {
  const [step, setStep] = useState<"idle" | "code" | "done">("idle");
  const [sentTo, setSentTo] = useState("");
  const [code, setCode] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  if (b.request) {
    return (
      <div className="mt-2 text-[13px]">
        요청 {b.request.approval_no} <Badge name={b.request.state} />
      </div>
    );
  }
  async function press() {
    setBusy(true); setErr("");
    try {
      const r = await post<{ existing: boolean; approval_no?: string; state?: string; sent_to?: string }>(`hd/turns/${b.turn_id}/request`);
      if (r.existing) { setMsg(`이미 열린 요청이 있습니다: ${r.approval_no} (${r.state})`); setStep("done"); await onChanged(); }
      else { setSentTo(r.sent_to ?? ""); setStep("code"); }
    } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  }
  async function confirmCode() {
    setBusy(true); setErr("");
    try {
      const r = await post<ApprovalRequest & { existing: boolean }>(`hd/turns/${b.turn_id}/confirm`, { code });
      setMsg(r.existing ? `이미 열린 요청이 있습니다: ${r.approval_no} (${r.state})` : `요청 ${r.approval_no}을(를) 만들었습니다. IT 운영 담당의 승인을 기다립니다.`);
      setStep("done");
      await onChanged();
    } catch (e) {
      // 재직이 아님(403 not_employed), 이미 풀림(409 not_locked·not_allowed), 시스템을 못 봄(503)은 문구 그대로 보인다
      setErr(errText(e));
      if (e instanceof ApiError && e.status !== 400 && e.status !== 401 && e.status !== 422) setStep("idle");
    } finally { setBusy(false); }
  }
  return (
    <div className="mt-2">
      {step === "idle" && <button className="btn btn-primary" disabled={busy} onClick={() => void press()}>{b.label}</button>}
      {step === "code" && (
        <div>
          <div className="mb-1 text-[12px]">{sentTo || "등록된 메일"}로 인증번호를 보냈습니다.</div>
          <div className="flex items-center gap-1.5">
            <input className="inp w-[110px]!" inputMode="numeric" maxLength={6} autoFocus autoComplete="one-time-code" aria-label="인증번호"
              value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
            <button className="btn btn-primary" disabled={busy || code.length !== 6} onClick={() => void confirmCode()}>확인</button>
            <button className="btn" disabled={busy} onClick={() => { setStep("idle"); setCode(""); }}>취소</button>
          </div>
        </div>
      )}
      {msg && <div className="text-[12px]">{msg}</div>}
      {err && <div className="text-[12px] text-danger" role="alert">{err}</div>}
    </div>
  );
}

function MyRequests({ rows, error, reload }: { rows: ApprovalRequest[]; error: string; reload: () => Promise<void> }) {
  const { notify, confirm } = useDialogs();
  async function cancel(no: string) {
    if (!(await confirm(`요청 ${no}을(를) 취소합니다.`, { ok: "요청 취소", danger: true }))) return;
    try { await post(`hd/requests/${encodeURIComponent(no)}/cancel`); notify(`${no}을(를) 취소했습니다.`); await reload(); }
    catch (e) { notify(errText(e), "error"); }
  }
  return (
    <Block title="내 요청" right={<Refresh onClick={() => void reload()} />}>
      <ErrorLine text={error} />
      {rows.length === 0 ? <Empty>요청이 없습니다.</Empty> : (
        <ul className="m-0 list-none p-0">
          {rows.map((r) => (
            <li key={r.approval_no} className="border-t border-line-soft py-2 text-[13px]">
              <div className="flex items-center justify-between gap-1"><span>{r.system_label} {r.kind}</span><Badge name={r.state} /></div>
              <div className="text-[12px] text-ink-2">{r.approval_no}, {dt(r.exec_at ?? r.decided_at ?? r.requested_at)}</div>
              {r.cancel_reason && <div className="text-[12px] text-ink-2">{r.cancel_reason}</div>}
              {r.exec_code && <div className="text-[12px] text-ink-2">결과 {r.exec_code}</div>}
              {r.state === "요청됨" && <div className="mt-1"><button className="btn btn-sm" onClick={() => void cancel(r.approval_no)}>요청 취소</button></div>}
            </li>
          ))}
        </ul>
      )}
    </Block>
  );
}
