// H08 감사 기록(IT-OPS·AUDIT): 조회(사건·행위자·에이전트·기간), 세부, 모델 호출 본문(90일 안, 열면 감사 기록), 무결성 검사 (01 6절).
// 수정·삭제는 화면에도 API에도 없다.
import { get, Modal, post, qs, useDialogs } from "@plant/ui";
import { useState } from "react";
import type { AuditDetail, AuditEvent, VerifyResult } from "../api";
import { dt, pretty } from "../lib/format";
import { Badge, Card, Empty, ErrorLine, Kv, PageTitle, errText, useLoad } from "../parts/Parts";

interface AuStatus {
  events: number;
  last_verify: { seq: number; at: string; result: string; actor_id: string | null; detail: Partial<VerifyResult> | null } | null;
  last_anchor: { anchor_seq: number; last_event_seq: number; anchored_at: string } | null;
  anchor_collected_upto: number | null; anchor_collected_at: string | null;
}

interface Filter { event: string; actor: string; agent_cd: string; from: string; to: string }
const EMPTY: Filter = { event: "", actor: "", agent_cd: "", from: "", to: "" };

export default function Audit() {
  const { notify } = useDialogs();
  const [draft, setDraft] = useState<Filter>(EMPTY);
  const [filter, setFilter] = useState<Filter>(EMPTY);
  const [more, setMore] = useState<AuditEvent[]>([]);
  const [nextSeq, setNextSeq] = useState<number | null>(null);
  const [sel, setSel] = useState<number | null>(null);
  const status = useLoad(() => get<AuStatus>("au/status"), []);
  const list = useLoad(async () => {
    const r = await get<{ events: AuditEvent[]; catalog: string[]; next_before_seq: number | null }>(`au/events${qs({ ...filter, limit: 100 })}`);
    setMore([]); setNextSeq(r.next_before_seq);
    return r;
  }, [filter]);
  const [verifying, setVerifying] = useState(false);
  const [verify, setVerify] = useState<VerifyResult | null>(null);

  async function loadMore() {
    if (!nextSeq) return;
    try {
      const r = await get<{ events: AuditEvent[]; next_before_seq: number | null }>(`au/events${qs({ ...filter, limit: 100, before_seq: nextSeq })}`);
      setMore((m) => [...m, ...r.events]); setNextSeq(r.next_before_seq);
    } catch (e) { notify(errText(e), "error"); }
  }
  async function runVerify() {
    setVerifying(true);
    try { setVerify(await post<VerifyResult>("au/verify")); await status.reload(); await list.reload(); }
    catch (e) { notify(errText(e), "error"); } finally { setVerifying(false); }
  }

  const rows = [...(list.data?.events ?? []), ...more];
  const s = status.data;
  return (
    <div>
      <PageTitle id="H08" title="감사 기록" />
      <ErrorLine text={list.error || status.error} />
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-[1fr_420px]">
        <div className="flex min-w-0 flex-col gap-3">
          <Card title="조회">
            <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); setFilter(draft); setSel(null); }}>
              <label className="flex flex-col gap-0.5"><span className="lbl">사건</span>
                <select className="inp w-[130px]" value={draft.event} onChange={(e) => setDraft({ ...draft, event: e.target.value })}>
                  <option value="">전부</option>
                  {(list.data?.catalog ?? []).map((ev) => <option key={ev} value={ev}>{ev}</option>)}
                </select>
              </label>
              <label className="flex flex-col gap-0.5"><span className="lbl">행위자 ID</span><input className="inp w-[120px]" value={draft.actor} onChange={(e) => setDraft({ ...draft, actor: e.target.value })} /></label>
              <label className="flex flex-col gap-0.5"><span className="lbl">에이전트</span><input className="inp w-[120px]" value={draft.agent_cd} onChange={(e) => setDraft({ ...draft, agent_cd: e.target.value })} /></label>
              <label className="flex flex-col gap-0.5"><span className="lbl">부터</span><input className="inp w-[130px]" type="date" value={draft.from} onChange={(e) => setDraft({ ...draft, from: e.target.value })} /></label>
              <label className="flex flex-col gap-0.5"><span className="lbl">까지</span><input className="inp w-[130px]" type="date" value={draft.to} onChange={(e) => setDraft({ ...draft, to: e.target.value })} /></label>
              <button className="btn btn-primary">조회</button>
              <button type="button" className="btn" onClick={() => { setDraft(EMPTY); setFilter(EMPTY); }}>지우기</button>
            </form>
          </Card>
          <Card title={`사건 ${rows.length}${nextSeq ? "+" : ""}`}>
            {rows.length === 0 ? <Empty>{list.loading ? "불러오는 중..." : "해당하는 사건이 없습니다."}</Empty> : (
              <div className="overflow-x-auto">
                <table className="tbl">
                  <thead><tr><th>순번</th><th>시각</th><th>행위자</th><th>대신한 사번</th><th>에이전트</th><th>사건</th><th>대상</th><th>결과</th></tr></thead>
                  <tbody>
                    {rows.map((e) => (
                      <tr key={e.seq} className={`click ${sel === e.seq ? "sel" : ""}`} onClick={() => setSel(e.seq)}>
                        <td>{e.seq}</td><td className="whitespace-nowrap">{dt(e.at, true)}</td>
                        <td>{e.actor_kind} {e.actor_id}</td><td>{e.on_behalf}</td><td>{e.agent_cd}</td>
                        <td className="whitespace-nowrap">{e.event}{e.has_body && <span className="badge badge-info ml-1">본문</span>}</td>
                        <td className="max-w-[220px] truncate" title={e.target ?? ""}>{e.target}</td>
                        <td><Badge name={e.result} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {nextSeq && <div className="mt-2 text-center"><button className="btn" onClick={() => void loadMore()}>더 보기</button></div>}
          </Card>
        </div>
        <div className="flex min-w-0 flex-col gap-3">
          <Card title="무결성" right={<button className="btn btn-primary" disabled={verifying} onClick={() => void runVerify()}>{verifying ? "검사 중..." : "무결성 검사"}</button>}>
            {s && <Kv rows={[
              ["사건 수", s.events],
              ["마지막 검사", s.last_verify ? <><Badge name={s.last_verify.result} /> {dt(s.last_verify.at)} · {s.last_verify.actor_id}</> : "아직 없음"],
              ["마지막 앵커", s.last_anchor ? `${s.last_anchor.anchor_seq} (사건 ${s.last_anchor.last_event_seq}까지) · ${dt(s.last_anchor.anchored_at)}` : "없음"],
              ["백업 서버가 가져감", s.anchor_collected_upto ? `${s.anchor_collected_upto}까지 · ${dt(s.anchor_collected_at)}` : "없음"],
            ]} />}
            {verify && <VerifyView r={verify} />}
            {!verify && s?.last_verify?.detail && (s.last_verify.detail.problems?.length || s.last_verify.detail.warnings?.length) ? <VerifyView r={s.last_verify.detail as VerifyResult} /> : null}
          </Card>
          {sel ? <Detail key={sel} seq={sel} /> : <Empty>사건을 고르면 세부가 보입니다.</Empty>}
        </div>
      </div>
    </div>
  );
}

function VerifyView({ r }: { r: VerifyResult }) {
  return (
    <div className="mt-2 border-t border-line-soft pt-2">
      <div className="mb-1">{r.ok ? <span className="badge badge-ok">통과</span> : <span className="badge badge-bad">실패</span>}
        <span className="ml-1 text-ink-2">사건 {r.checked}건 · 앵커 {r.anchors_checked} · 백업 구역 사본 {r.external_checked}</span></div>
      {(r.problems ?? []).map((p, i) => <div key={i} className="text-danger">순번 {String(p.seq)}: {p.reason}</div>)}
      {(r.warnings ?? []).map((w, i) => <div key={i} className="text-[12px]"><span className="badge badge-warn">주의</span> {w}</div>)}
    </div>
  );
}

function Detail({ seq }: { seq: number }) {
  const { notify, confirm } = useDialogs();
  const { data: d, error } = useLoad(() => get<AuditDetail>(`au/events/${seq}`), [seq]);
  const [body, setBody] = useState<{ prompt: unknown; response: unknown; purpose: string | null } | null>(null);
  if (error) return <ErrorLine text={error} />;
  if (!d) return <Empty>불러오는 중...</Empty>;
  async function openBody() {
    if (!(await confirm("모델 호출 본문(가림 뒤 프롬프트와 응답)을 엽니다.\n열면 감사 기록(본문열람)에 남습니다.", { ok: "열기" }))) return;
    try { setBody(await post(`au/events/${seq}/llm-body`)); } catch (e) { notify(errText(e), "error"); }
  }
  return (
    <Card title={`사건 ${d.seq} · ${d.event}`} right={d.has_body && <button className="btn" onClick={() => void openBody()}>모델 호출 본문 열기</button>}>
      <Kv rows={[
        ["시각", dt(d.at, true)], ["행위자", `${d.actor_kind} ${d.actor_id ?? ""}`], ["대신한 사번", d.on_behalf], ["에이전트", d.agent_cd],
        ["대상", d.target], ["결과", <Badge name={d.result}>{d.result}</Badge>], ["인자 요약", <code className="text-[11px]">{d.args_hash}</code>],
        ["앞 줄 해시", <code className="text-[11px]">{d.prev_hash}</code>], ["이 줄 해시", <code className="text-[11px]">{d.row_hash}</code>],
        ["본문", d.body ? `${d.body.purpose ?? ""} · ${dt(d.body.created_at)} (90일 뒤 지움)` : (d.event === "LLM호출" ? "지웠거나 없음" : "")],
      ]} />
      <div className="mt-2 mb-0.5 text-ink-2">세부</div>
      <pre className="pre max-h-[320px] overflow-auto">{pretty(d.detail)}</pre>
      {body && (
        <Modal title={`모델 호출 본문 · 사건 ${seq} (본문열람 기록됨)`} onClose={() => setBody(null)} width={720}>
          <div className="mb-1 font-semibold">프롬프트(가림 뒤)</div>
          <pre className="pre mb-2 max-h-[300px] overflow-auto">{pretty(body.prompt)}</pre>
          <div className="mb-1 font-semibold">응답(원 응답·정리한 응답)</div>
          <pre className="pre max-h-[300px] overflow-auto">{pretty(body.response)}</pre>
        </Modal>
      )}
    </Card>
  );
}
