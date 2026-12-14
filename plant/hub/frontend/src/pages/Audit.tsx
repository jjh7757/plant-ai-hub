// H08 감사 기록(IT-OPS·AUDIT): 조회(사건·행위자·에이전트·기간), 세부, 모델 호출 본문(90일 안, 열면 감사 기록), 무결성 검사 (01 6절).
// 수정·삭제는 화면에도 API에도 없다.
import { get, Modal, post, qs, useDialogs } from "@plant/ui";
import { Fragment, useState } from "react";
import type { AuditDetail, AuditEvent, VerifyResult } from "../api";
import { dt, pretty } from "../lib/format";
import { Badge, Empty, ErrorLine, Info, Kv, PageTitle, errText, useLoad } from "../parts/Parts";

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
  const [more2, setMore2] = useState(false);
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
  const lastDetail = s?.last_verify?.detail;
  const shown = verify ?? (lastDetail?.problems?.length || lastDetail?.warnings?.length ? (lastDetail as VerifyResult) : null);
  return (
    <div>
      <PageTitle title="감사 기록"><button className="btn" disabled={verifying} onClick={() => void runVerify()}>{verifying ? "검사 중..." : "무결성 검사"}</button></PageTitle>
      <ErrorLine text={list.error || status.error} />
      {s && <Info rows={[
        ["전체 사건", s.events.toLocaleString("ko-KR")],
        ["무결성", s.last_verify ? <><Badge name={s.last_verify.result} /> <span className="text-ink-2">{dt(s.last_verify.at)}</span></> : "검사 이력이 없습니다"],
        ["백업 완료", s.anchor_collected_at ? dt(s.anchor_collected_at) : "대기 중"],
      ]} />}
      {shown && <VerifyView r={shown} />}
      <form className="mb-3 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); setFilter(draft); setSel(null); }}>
        <label className="fld"><span>사건</span>
          <select className="inp w-[150px]!" value={draft.event} onChange={(e) => setDraft({ ...draft, event: e.target.value })}>
            <option value="">전부</option>
            {(list.data?.catalog ?? []).map((ev) => <option key={ev} value={ev}>{ev}</option>)}
          </select>
        </label>
        <label className="fld"><span>행위자</span><input className="inp w-[130px]!" value={draft.actor} onChange={(e) => setDraft({ ...draft, actor: e.target.value })} /></label>
        {more2 && <><label className="fld"><span>에이전트</span><input className="inp w-[130px]!" value={draft.agent_cd} onChange={(e) => setDraft({ ...draft, agent_cd: e.target.value })} /></label>
        <label className="fld"><span>부터</span><input className="inp w-[150px]!" type="date" value={draft.from} onChange={(e) => setDraft({ ...draft, from: e.target.value })} /></label>
        <label className="fld"><span>까지</span><input className="inp w-[150px]!" type="date" value={draft.to} onChange={(e) => setDraft({ ...draft, to: e.target.value })} /></label></>}
        <button className="btn btn-primary">조회</button>
        {!more2 && <button type="button" className="btn" onClick={() => setMore2(true)}>상세 조건</button>}
        {JSON.stringify(filter) !== JSON.stringify(EMPTY) && <button type="button" className="btn" onClick={() => { setDraft(EMPTY); setFilter(EMPTY); }}>초기화</button>}
      </form>
      {rows.length === 0 ? <Empty>{list.loading ? "불러오는 중..." : "해당하는 사건이 없습니다."}</Empty> : (
        <div className="overflow-x-auto">
          <table className="tbl">
            <thead><tr><th>시각</th><th>사건</th><th>결과</th><th>행위자</th><th>대상</th></tr></thead>
            <tbody>
              {rows.map((e) => (
                <Fragment key={e.seq}>
                  <tr className={`click ${sel === e.seq ? "sel" : ""}`} onClick={() => setSel(sel === e.seq ? null : e.seq)}>
                    <td className="t">{dt(e.at, true)}</td><td className="whitespace-nowrap">{e.event}</td><td><Badge name={e.result} /></td>
                    <td>{e.actor_kind} {e.actor_id}</td><td className="max-w-[300px] truncate" title={e.target ?? ""}>{e.target}</td>
                  </tr>
                  {sel === e.seq && <tr className="exp"><td colSpan={5}><Detail seq={e.seq} /></td></tr>}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {nextSeq && <button className="btn mt-3" onClick={() => void loadMore()}>더 보기</button>}
    </div>
  );
}

function VerifyView({ r }: { r: VerifyResult }) {
  return (
    <div className="mb-6">
      <div><Badge name={r.ok ? "통과" : "실패"} /> <span className="text-ink-2">사건 {r.checked}건, 앵커 {r.anchors_checked}개를 검사했습니다.</span></div>
      {(r.problems ?? []).map((p, i) => <div key={i} className="text-danger">순번 {String(p.seq)}: {p.reason}</div>)}
      {(r.warnings ?? []).map((w, i) => <div key={i} className="text-ink-2">{w}</div>)}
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
    if (!(await confirm("모델에 보낸 글과 응답을 엽니다.\n열람 기록이 남습니다.", { ok: "열기" }))) return;
    try { setBody(await post(`au/events/${seq}/llm-body`)); } catch (e) { notify(errText(e), "error"); }
  }
  return (
    <div className="flex flex-col gap-3">
      <Kv rows={[
        ["순번", d.seq], ["요청한 직원", d.on_behalf], ["에이전트", d.agent_cd], ["인자 해시", d.args_hash && <code>{d.args_hash}</code>], ["이전 해시", <code>{d.prev_hash}</code>], ["현재 해시", <code>{d.row_hash}</code>],
        ["모델 호출 본문", d.body ? `${d.body.purpose ?? ""} ${dt(d.body.created_at)}` : ""],
      ]} />
      <pre className="pre max-h-[320px] overflow-auto">{pretty(d.detail)}</pre>
      {d.has_body && <div><button className="btn" onClick={() => void openBody()}>모델 호출 본문 열기</button></div>}
      {body && (
        <Modal title={`모델 호출 본문 · 사건 ${seq}`} onClose={() => setBody(null)} width={720}>
          <div className="mb-1 font-medium">보낸 글</div>
          <pre className="pre mb-2 max-h-[300px] overflow-auto">{pretty(body.prompt)}</pre>
          <div className="mb-1 font-medium">응답</div>
          <pre className="pre max-h-[300px] overflow-auto">{pretty(body.response)}</pre>
        </Modal>
      )}
    </div>
  );
}
