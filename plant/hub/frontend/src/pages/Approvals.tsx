// H07 승인함(IT-OPS): 대기·처리 목록, 근거, 승인(2단계 인증 재확인)·반려 (01 5절).
// - 근거(요청 시점 계정 상태·재직)와 에이전트 의견은 따로 보인다. 에이전트 의견은 참고용이다(5.2절 5).
// - 직원이 대화에 쓴 글은 승인자가 직접 연다. 열면 감사 기록 `본문열람`이 남는다.
// - 승인마다 그 건에 묶인 인증번호를 다시 받는다: [인증번호 받기] → [승인] 두 단계. 로그인 때의 2단계 인증으로 대신하지 않는다.
// - 승인 직전에 허브가 계정 상태를 다시 보고, 이미 풀렸으면 `취소`(409 already_resolved)로 닫는다.
import { ApiError, get, Modal, post, useDialogs } from "@plant/ui";
import { useState } from "react";
import { useNavigate, useParams } from "react-router";
import type { ApprovalRequest, Turn } from "../api";
import { evidenceRows } from "../lib/evidence";
import { dt, pretty } from "../lib/format";
import { APPROVAL_TABS, inTab, type ApprovalTab } from "../lib/status";
import { useMe } from "../shell/MeContext";
import { Badge, Card, Empty, ErrorLine, Kv, PageTitle, errText, useLoad } from "../parts/Parts";

export default function Approvals() {
  const { no } = useParams();
  const navigate = useNavigate();
  const [tab, setTab] = useState<ApprovalTab>("pending");
  const list = useLoad(() => get<{ requests: ApprovalRequest[]; pending: number }>("ap/requests"), []);
  const rows = (list.data?.requests ?? []).filter((r) => inTab(tab, r.state));
  return (
    <div>
      <PageTitle id="H07" title="승인함">
        <button className="btn" onClick={() => void list.reload()}>새로 고침</button>
      </PageTitle>
      <ErrorLine text={list.error} />
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-[minmax(420px,1fr)_1.2fr]">
        <Card title={<div className="tab-strip -my-1.5" role="tablist">
          {APPROVAL_TABS.map((t) => (
            <button key={t.key} role="tab" aria-selected={tab === t.key} className={`tab ${tab === t.key ? "on" : ""}`} onClick={() => setTab(t.key)}>
              {t.label}{t.key === "pending" && list.data ? ` ${list.data.pending}` : ""}
            </button>
          ))}
        </div>}>
          {rows.length === 0 ? <Empty>{list.loading ? "불러오는 중..." : "해당하는 요청이 없습니다."}</Empty> : (
            <table className="tbl">
              <thead><tr><th>승인 번호</th><th>상태</th><th>요청자</th><th>요청</th><th>요청 시각</th></tr></thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.approval_no} className={`click ${r.approval_no === no ? "sel" : ""}`} onClick={() => navigate(`/approvals/${r.approval_no}`)}>
                    <td className="whitespace-nowrap">{r.approval_no}</td>
                    <td><Badge name={r.state} /></td>
                    <td>{r.requester_name} ({r.requester_emp_no})<div className="text-[12px] text-ink-2">{r.requester_dept}</div></td>
                    <td>{r.system_label} {r.kind}</td>
                    <td className="whitespace-nowrap">{dt(r.requested_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
        {no ? <Detail key={no} no={no} onChanged={() => void list.reload()} /> : <Empty>왼쪽에서 요청을 고르십시오.</Empty>}
      </div>
    </div>
  );
}

function Detail({ no, onChanged }: { no: string; onChanged: () => void }) {
  const { me } = useMe();
  const { notify, confirm } = useDialogs();
  const { data: r, error, reload } = useLoad(() => get<ApprovalRequest>(`ap/requests/${encodeURIComponent(no)}`), [no]);
  const [conv, setConv] = useState<Turn[] | null>(null);
  const [step, setStep] = useState<"idle" | "code">("idle");
  const [sentTo, setSentTo] = useState("");
  const [code, setCode] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  if (error) return <ErrorLine text={error} />;
  if (!r) return <Empty>불러오는 중...</Empty>;
  const pending = r.state === "요청됨";
  const self = !!me?.user.emp_no && me.user.emp_no === r.requester_emp_no;
  const canAct = pending && !!me?.can_approve && !self;
  const after = async () => { setStep("idle"); setCode(""); setNote(""); await reload(); onChanged(); };

  async function openConversation() {
    if (!(await confirm("직원이 대화에 쓴 글을 엽니다.\n열면 감사 기록(본문열람)에 남습니다.", { ok: "열기" }))) return;
    try { setConv((await get<{ turns: Turn[] }>(`ap/requests/${encodeURIComponent(no)}/conversation`)).turns); }
    catch (e) { notify(errText(e), "error"); }
  }
  async function sendCode() {
    setBusy(true); setErr("");
    try {
      const out = await post<{ sent_to?: string }>(`ap/requests/${encodeURIComponent(no)}/mfa`);
      setSentTo(out?.sent_to ?? ""); setStep("code");
    } catch (e) { setErr(errText(e)); await reload(); } finally { setBusy(false); }
  }
  async function approve() {
    setBusy(true); setErr("");
    try {
      await post(`ap/requests/${encodeURIComponent(no)}/approve`, { code, note: note || undefined });
      notify(`${no}을(를) 승인했습니다. 승인 실행기가 실행합니다.`);
      await after();
    } catch (e) {
      if (e instanceof ApiError && e.code === "already_resolved") { notify(e.message); await after(); }
      else setErr(errText(e));
    } finally { setBusy(false); }
  }
  async function reject() {
    if (!(await confirm(`${no}을(를) 반려합니다.${note ? `\n의견: ${note}` : ""}`, { ok: "반려", danger: true }))) return;
    setBusy(true); setErr("");
    try { await post(`ap/requests/${encodeURIComponent(no)}/reject`, { note: note || undefined }); notify(`${no}을(를) 반려했습니다.`); await after(); }
    catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  }

  const ev = evidenceRows(r.evidence, r.employment);
  return (
    <div className="flex min-w-0 flex-col gap-3">
      <Card title={<>{r.approval_no} <Badge name={r.state} /></>} right={<button className="btn" onClick={() => void reload()}>새로 고침</button>}>
        <Kv rows={[
          ["요청", `${r.system_label} ${r.kind}`],
          ["대상(요청자 본인)", `${r.requester_name ?? ""} (${r.target_emp_no}) ${r.requester_dept ?? ""}`],
          ["요청 시각", dt(r.requested_at, true)],
          ["메일 인증번호 확인", dt(r.mfa_confirmed_at, true)],
          ["만료", dt(r.expires_at)],
          ["대화·에이전트", `대화 ${r.conversation_id ?? ""} · ${r.agent_cd ?? ""}`],
        ]} />
      </Card>
      <Card title="근거: 요청 시점 계정 상태" right={<span className="text-[12px] text-ink-2">허브가 IF-AI-02로 조회한 값</span>}>
        {ev.length === 0 ? <Empty>근거가 없습니다.</Empty> : (
          <table className="tbl"><tbody>
            {ev.map((x) => <tr key={x.label}><th className="w-[160px]">{x.label}</th><td>{x.warn ? <span className="badge badge-warn">{x.value}</span> : x.value}</td></tr>)}
          </tbody></table>
        )}
        <div className="mt-2 text-[12px] text-ink-2">승인 직전에 허브가 상태를 다시 조회합니다. 이미 풀렸으면 승인하지 않고 취소합니다.</div>
      </Card>
      <Card title="에이전트 의견(참고용)">
        <div className="note-agent">
          {r.agent_note?.text ? <div style={{ whiteSpace: "pre-wrap" }}>{r.agent_note.text}</div> : <span className="text-ink-2">의견 없음</span>}
          <div className="mt-1 text-[12px] text-ink-2">에이전트가 정해진 문장틀{r.agent_note?.template_id ? `(${r.agent_note.template_id})` : ""}로 쓴 글입니다. 판단 근거가 아닙니다.</div>
        </div>
        <div className="mt-2">
          <button className="btn" onClick={() => void openConversation()}>직원 대화 열기(본문열람 기록)</button>
        </div>
      </Card>
      {pending && (
        <Card title="처리">
          {!me?.can_approve && <div className="mb-2 text-ink-2">사번이 있는 IT-OPS만 승인·반려할 수 있습니다(관리자 계정은 승인하지 않습니다).</div>}
          {self && <div className="mb-2 text-danger">본인이 요청한 건은 승인·반려할 수 없습니다.</div>}
          <label className="mb-2 grid grid-cols-[110px_1fr] items-center gap-2">
            <span className="lbl">의견</span>
            <input className="inp" maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} disabled={!canAct} />
          </label>
          {step === "code" && (
            <div className="mb-2 border border-line-soft bg-warn-soft p-2">
              <div className="mb-1">{sentTo ? `${sentTo}(으)로` : "등록된 메일로"} 이 건의 승인용 인증번호를 보냈습니다.</div>
              <label className="grid grid-cols-[110px_160px] items-center gap-2">
                <span className="lbl">인증번호</span>
                <input className="inp" inputMode="numeric" maxLength={6} autoFocus autoComplete="one-time-code" value={code}
                  onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
              </label>
            </div>
          )}
          <ErrorLine text={err} />
          <div className="flex flex-wrap justify-end gap-1.5">
            <button className="btn btn-danger" disabled={!canAct || busy} onClick={() => void reject()}>반려</button>
            {step === "idle"
              ? <button className="btn btn-primary" disabled={!canAct || busy} onClick={() => void sendCode()}>승인: 인증번호 받기</button>
              : <>
                <button className="btn" disabled={busy} onClick={() => void sendCode()}>다시 보내기</button>
                <button className="btn btn-primary" disabled={!canAct || busy || code.length !== 6} onClick={() => void approve()}>승인</button>
              </>}
          </div>
        </Card>
      )}
      {!pending && (
        <Card title="처리 결과">
          <Kv rows={[
            ["승인자", r.approver_emp_no],
            ["승인 2단계 인증", dt(r.approver_mfa_at, true)],
            ["처리 시각", dt(r.decided_at, true)],
            ["의견", r.decision_note],
            ["취소 사유", r.cancel_reason],
            ["실행", r.exec_at ? `${dt(r.exec_at, true)} · ${r.exec_code ?? ""}${r.exec_http_status ? ` (HTTP ${r.exec_http_status})` : ""}` : (r.exec_started_at ? `시작 ${dt(r.exec_started_at, true)}` : "")],
            ["결과 알림", dt(r.notified_at, true)],
          ]} />
          {r.approve_check && <details className="mt-2"><summary className="cursor-pointer text-ink-2">승인 직전 재조회</summary><pre className="pre">{pretty(r.approve_check)}</pre></details>}
          {r.exec_result && <details className="mt-1"><summary className="cursor-pointer text-ink-2">시스템 응답</summary><pre className="pre">{pretty(r.exec_result)}</pre></details>}
        </Card>
      )}
      {conv && (
        <Modal title={`대화 ${r.conversation_id} (본문열람 기록됨)`} onClose={() => setConv(null)} width={560}>
          {conv.map((t) => (
            <div key={t.turn_id} className="mb-1.5">
              <span className="badge mr-1">{t.speaker}</span><span className="text-[12px] text-ink-2">{dt(t.created_at, true)}</span>
              {t.masked && <span className="badge badge-warn ml-1">가림</span>}
              <div style={{ whiteSpace: "pre-wrap" }}>{t.text}</div>
            </div>
          ))}
        </Modal>
      )}
    </div>
  );
}
