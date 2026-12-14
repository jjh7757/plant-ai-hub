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
import { Badge, Block, Empty, ErrorLine, Info, Kv, PageTitle, Refresh, Tabs, errText, useLoad } from "../parts/Parts";

export default function Approvals() {
  const { no } = useParams();
  return no ? <Detail key={no} no={no} /> : <List />;
}

function List() {
  const navigate = useNavigate();
  const [tab, setTab] = useState<ApprovalTab>("pending");
  const list = useLoad(() => get<{ requests: ApprovalRequest[]; pending: number }>("ap/requests"), []);
  const rows = (list.data?.requests ?? []).filter((r) => inTab(tab, r.state));
  return (
    <div>
      <PageTitle title="승인함"><Refresh onClick={() => void list.reload()} /></PageTitle>
      <Tabs items={APPROVAL_TABS.map((t) => ({ key: t.key, label: t.key === "pending" && list.data ? `${t.label} ${list.data.pending}` : t.label }))} on={tab} onPick={setTab} />
      <ErrorLine text={list.error} />
      {rows.length === 0 ? <Empty>{list.loading ? "불러오는 중..." : "해당하는 요청이 없습니다."}</Empty> : (
        <table className="tbl">
          <thead><tr><th>요청</th><th>요청자</th><th>상태</th><th>요청 시각</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.approval_no} className="click" onClick={() => navigate(`/approvals/${r.approval_no}`)}>
                <td>{r.system_label} {r.kind}</td><td>{r.requester_name} <span className="text-ink-2">{r.requester_dept}</span></td><td><Badge name={r.state} /></td><td className="t">{dt(r.requested_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function Detail({ no }: { no: string }) {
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
  const after = async () => { setStep("idle"); setCode(""); setNote(""); await reload(); };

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
    <div>
      <PageTitle title={`${r.system_label} ${r.kind}`} state={<Badge name={r.state} />}><Refresh onClick={() => void reload()} /></PageTitle>
      <Info rows={[
        ["요청자", `${r.requester_name ?? ""} (${r.target_emp_no}) ${r.requester_dept ?? ""}`],
        ["요청 시각", dt(r.requested_at)],
        ["만료", pending ? dt(r.expires_at) : ""],
      ]} />
      <div className="split">
        <div className="min-w-0">
          <Block title="계정 상태">
            {ev.length === 0 ? <Empty>조회된 상태가 없습니다.</Empty> : (
              <table className="tbl"><tbody>
                {ev.map((x) => <tr key={x.label}><td className="w-[200px] text-ink-2">{x.label}</td><td>{x.warn ? <Badge name="경고">{x.value}</Badge> : x.value}</td></tr>)}
              </tbody></table>
            )}
          </Block>
          <Block title={<>에이전트 의견<span className="badge ml-2 font-normal">참고용</span></>}
            right={<button className="btn" onClick={() => void openConversation()}>직원 대화 열기</button>}>
            <div className="doc" style={{ whiteSpace: "pre-wrap" }}>{r.agent_note?.text || <span className="text-ink-2">작성된 의견이 없습니다.</span>}</div>
          </Block>
          {!pending && (
            <Block title="처리 결과">
              <Kv rows={[
                ["승인자", r.approver_emp_no],
                ["처리 시각", dt(r.decided_at, true)],
                ["의견", r.decision_note],
                ["취소 사유", r.cancel_reason],
                ["실행", r.exec_at ? `${dt(r.exec_at, true)} ${r.exec_code ?? ""}${r.exec_http_status ? ` (HTTP ${r.exec_http_status})` : ""}` : (r.exec_started_at ? `시작 ${dt(r.exec_started_at, true)}` : "")],
              ]} />
              {r.approve_check && <details className="mt-3"><summary>승인 직전 계정 상태</summary><pre className="pre mt-2">{pretty(r.approve_check)}</pre></details>}
              {r.exec_result && <details className="mt-2"><summary>시스템 응답</summary><pre className="pre mt-2">{pretty(r.exec_result)}</pre></details>}
            </Block>
          )}
        </div>
        {pending && (
          <aside>
            <Block title="처리">
              {!me?.can_approve && <div className="mb-3 text-ink-2">사번이 있는 IT 운영 담당만 처리할 수 있습니다.</div>}
              {self && <div className="mb-3 text-danger">본인이 요청한 건은 처리할 수 없습니다.</div>}
              <label className="fld mb-3"><span>의견</span>
                <textarea className="inp" rows={2} maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} disabled={!canAct} />
              </label>
              {step === "code" && (
                <div className="mb-3">
                  <label className="fld"><span>인증번호</span>
                    <input className="inp" inputMode="numeric" maxLength={6} autoFocus autoComplete="one-time-code" value={code}
                      onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
                  </label>
                  <div className="mt-1 text-[12px] text-ink-2">{sentTo || "등록된 메일"}로 보냈습니다. <button type="button" className="link cursor-pointer" disabled={busy} onClick={() => void sendCode()}>다시 보내기</button></div>
                </div>
              )}
              <ErrorLine text={err} />
              <div className="flex gap-2">
                {step === "idle"
                  ? <button className="btn btn-primary flex-1" disabled={!canAct || busy} onClick={() => void sendCode()}>승인 인증번호 받기</button>
                  : <button className="btn btn-primary flex-1" disabled={!canAct || busy || code.length !== 6} onClick={() => void approve()}>승인</button>}
                <button className="btn btn-danger" disabled={!canAct || busy} onClick={() => void reject()}>반려</button>
              </div>
            </Block>
          </aside>
        )}
      </div>
      {conv && (
        <Modal title={`대화 ${r.conversation_id}`} onClose={() => setConv(null)} width={560}>
          {conv.map((t) => (
            <div key={t.turn_id} className="mb-3">
              <div className="text-[12px] text-ink-2"><span className="font-medium text-ink">{t.speaker}</span> {dt(t.created_at, true)}{t.masked && <span className="badge badge-warn ml-2">비공개 처리</span>}</div>
              <div style={{ whiteSpace: "pre-wrap" }}>{t.text}</div>
            </div>
          ))}
        </Modal>
      )}
    </div>
  );
}
