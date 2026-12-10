// 02-06 부재설정 (02 5.6절, 7.6절): 사원 누구나 자기 부재를 정한다. 머리 띠 이름 메뉴에서 연다.
// 탭 [내 부재](목록 + 입력) [나를 대결자로 정한 부재] [대결 처리 내역]. 사번은 서버가 세션에서 정하므로 요청에 싣지 않는다.
import { get, post, useDialogs } from "@plant/ui";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";
import { useGwData } from "../shell/GwData";
import { Badge, type BadgeTone } from "../parts/Badge";
import { DataTable } from "../parts/DataTable";
import { EmpSearchBox, type EmpHit } from "../parts/EmpSearchBox";
import { FormRow } from "../parts/FormRow";
import { ReasonDialog } from "../parts/ReasonDialog";
import { TabStrip } from "../parts/TabStrip";
import { errMsg, fmtDateTime, qs } from "../lib/format";

interface Mine {
  absence_seq: number; from_date: string; to_date: string; reason: string; reason_text: string | null; delegate_emp_no: string | null;
  delegate_label: string | null; status: string; set_kind: string; set_by_label: string | null; set_reason: string | null;
  check_yn: boolean; check_reason: string | null; declined_at: string | null; decline_reason: string | null; updated_at: string;
  can_cancel: boolean; can_end_today: boolean;
}
interface AsDelegate { absence_seq: number; emp_no: string; emp_label: string; from_date: string; to_date: string; reason: string; status: string; can_decline: boolean }
interface AbsList { mine: Mine[]; as_delegate: AsDelegate[]; limits: { today: string; max_days: number } }
interface Act { absence_seq: number; owner_label: string; acted_at: string; doc_id: string; form_name: string; title: string; action: string; actor_emp_no: string; actor_label: string }
interface Acts { by_delegate: Act[]; as_delegate: Act[] }
interface Preview { blocks: { code: string; message: string }[]; warnings: ({ code?: string; message: string } | string)[]; waiting_count: number; message: string }
interface Candidate { emp_no: string; label: string; dept_name: string; rank_no: number; group: string }
interface CodeRow { code: string; name: string; use_yn: boolean }

type Tab = "mine" | "delegate" | "acts";
const TABS: { id: Tab; label: string }[] = [
  { id: "mine", label: "내 부재" }, { id: "delegate", label: "나를 대결자로 정한 부재" }, { id: "acts", label: "대결 처리 내역" },
];
const STATUS_TONE: Record<string, BadgeTone> = { 예정: "info", 진행: "ok", 끝남: "neutral", 취소: "neutral" };
const StatusB = ({ s }: { s: string }) => <Badge tone={STATUS_TONE[s] ?? "neutral"}>{s}</Badge>;
const warnText = (w: Preview["warnings"][number]) => (typeof w === "string" ? w : w.message);

/** 대결자 후보를 사원 검색 칸의 모양으로 바꿔 찾는다(같은 부서·위 부서의 파트장 이상이 먼저, 7.6절) */
const findCandidates = async (q: string): Promise<EmpHit[]> => {
  const r = await get<{ rows: Candidate[] }>(`al/my-absences/candidates${qs({ q })}`);
  return r.rows.map((c) => ({ emp_no: c.emp_no, label: c.label, dept_name: c.dept_name, badges: c.group ? [c.group] : [] }));
};

export default function MyAbsence() {
  const { notify, confirm } = useDialogs();
  const { reloadCounts } = useGwData();
  const [tab, setTab] = useState<Tab>("mine");
  const [list, setList] = useState<AbsList | null>(null);
  const [acts, setActs] = useState<Acts | null>(null);
  const [err, setErr] = useState("");
  const [reasons, setReasons] = useState<CodeRow[]>([]);
  const [cancelFor, setCancelFor] = useState<Mine | null>(null);
  const [declineFor, setDeclineFor] = useState<AsDelegate | null>(null);

  const load = useCallback(() => {
    get<AbsList>("al/my-absences").then((r) => { setList(r); setErr(""); }).catch((e) => setErr(errMsg(e, "부재 목록을 받지 못했습니다.")));
    reloadCounts(); // 머리 띠의 부재 배지도 다시 읽는다
  }, [reloadCounts]);
  useEffect(() => { load(); get<CodeRow[]>("sy/codes/2509").then((r) => setReasons(r.filter((c) => c.use_yn !== false))).catch(() => {}); }, [load]);
  useEffect(() => {
    if (tab !== "acts") return;
    get<Acts>("al/my-absences/acts").then(setActs).catch((e) => setErr(errMsg(e)));
  }, [tab]);

  // 편집 중인 줄(고치기)
  const [editing, setEditing] = useState<Mine | null>(null);
  const [formNo, setFormNo] = useState(0); // 저장하면 입력 칸을 비운다

  async function endToday(a: Mine) {
    if (!(await confirm("오늘로 부재를 끝냅니다. 계속하시겠습니까?", { ok: "오늘 끝내기" }))) return;
    try { await post(`al/my-absences/${a.absence_seq}/end-today`); notify("부재를 오늘로 끝냈습니다."); load(); } catch (e) { notify(errMsg(e), "error"); }
  }

  return (
    <div className="mx-auto max-w-[980px] p-3" data-screen="02-06">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h1 className="mr-2 text-[15px] font-semibold">부재설정</h1>
        <span className="flex-1" />
        <Link to="/me" className="btn inline-flex items-center">내 정보</Link>
      </div>
      {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
      <TabStrip tabs={TABS} value={tab} onChange={setTab} />
      <div className="panel border-t-0 p-3">
        {!list && !err && <div className="text-ink-2">불러오는 중...</div>}

        {list && tab === "mine" && (
          <div className="space-y-4">
            <DataTable<Mine> rows={list.mine} rowKey={(r) => r.absence_seq} empty="정해 둔 부재가 없습니다."
              columns={[
                { key: "f", header: "시작일", className: "whitespace-nowrap", render: (r) => r.from_date },
                { key: "t", header: "종료일", className: "whitespace-nowrap", render: (r) => r.to_date },
                { key: "r", header: "사유", render: (r) => <span>{r.reason}{r.reason_text ? <span className="text-ink-2"> · {r.reason_text}</span> : null}</span> },
                { key: "d", header: "대결자", render: (r) => <span>{r.delegate_label ?? <span className="text-ink-2">없음</span>}{r.check_yn && <Badge tone="warn" title={r.check_reason ?? ""}>점검</Badge>}</span> },
                { key: "s", header: "상태", render: (r) => <StatusB s={r.status} /> },
                { key: "b", header: "설정자", render: (r) => (r.set_kind === "결재관리자" ? <span title={r.set_reason ?? ""}>{r.set_by_label ?? "결재관리자"} (대신 설정){r.set_reason ? ` · ${r.set_reason}` : ""}</span> : "본인") },
                { key: "u", header: "최종작업일시", className: "whitespace-nowrap", render: (r) => fmtDateTime(r.updated_at) },
                { key: "a", header: "", render: (r) => (
                  <span className="flex gap-1">
                    {r.can_cancel && <button className="btn" onClick={() => setEditing(r)}>고치기</button>}
                    {r.can_end_today && <button className="btn" onClick={() => void endToday(r)}>오늘 끝내기</button>}
                    {r.can_cancel && <button className="btn btn-danger" onClick={() => setCancelFor(r)}>취소</button>}
                  </span>) },
              ]} />
            <AbsenceForm key={`${editing?.absence_seq ?? "new"}:${formNo}`} editing={editing} reasons={reasons} today={list.limits.today} maxDays={list.limits.max_days}
              onCancelEdit={() => setEditing(null)}
              onSaved={(msg) => { setEditing(null); setFormNo((n) => n + 1); notify(msg); load(); }} />
          </div>
        )}

        {list && tab === "delegate" && (
          <DataTable<AsDelegate> rows={list.as_delegate} rowKey={(r) => r.absence_seq} empty="나를 대결자로 정한 부재가 없습니다."
            columns={[
              { key: "o", header: "원 결재자", render: (r) => r.emp_label },
              { key: "p", header: "기간", render: (r) => `${r.from_date} ~ ${r.to_date}` },
              { key: "r", header: "사유 구분", render: (r) => r.reason },
              { key: "s", header: "상태", render: (r) => <StatusB s={r.status} /> },
              { key: "a", header: "", render: (r) => (r.can_decline ? <button className="btn btn-danger" onClick={() => setDeclineFor(r)}>대결 거절</button> : null) },
            ]} />
        )}

        {tab === "acts" && (
          <div className="space-y-4">
            {!acts && <div className="text-ink-2">불러오는 중...</div>}
            {acts && (
              <>
                <div>
                  <div className="mb-1 font-semibold">내 부재 중 대결자가 처리한 것</div>
                  <ActTable rows={acts.by_delegate} who="대결자" />
                </div>
                <div>
                  <div className="mb-1 font-semibold">내가 대결로 처리한 것</div>
                  <ActTable rows={acts.as_delegate} who="원 결재자" />
                </div>
              </>
            )}
          </div>
        )}
      </div>

      {cancelFor && (
        <ReasonDialog title="부재 취소" description={`${cancelFor.from_date} ~ ${cancelFor.to_date} 부재를 취소합니다.`} okLabel="취소하기" danger
          onSubmit={async (reason) => { await post(`al/my-absences/${cancelFor.absence_seq}/cancel`, { reason }); notify("부재를 취소했습니다."); setEditing(null); load(); }}
          onClose={() => setCancelFor(null)} />
      )}
      {declineFor && (
        <ReasonDialog title="대결 거절" description={`${declineFor.emp_label}의 부재 대결을 거절합니다. 그 부재의 대결자가 비고 원 결재자에게 알려 줍니다.`} okLabel="거절하기" danger
          onSubmit={async (reason) => { await post(`al/delegations/${declineFor.absence_seq}/decline`, { reason }); notify("대결을 거절했습니다."); load(); }}
          onClose={() => setDeclineFor(null)} />
      )}
    </div>
  );
}

function ActTable({ rows, who }: { rows: Act[]; who: string }) {
  return (
    <DataTable<Act> rows={rows} rowKey={(r, i) => `${r.absence_seq}:${r.doc_id}:${i}`} empty="처리한 내역이 없습니다."
      columns={[
        { key: "t", header: "처리일시", render: (r) => fmtDateTime(r.acted_at) },
        { key: "w", header: who, render: (r) => (who === "대결자" ? r.actor_label : r.owner_label) },
        { key: "d", header: "결재 문서 ID", render: (r) => <Link className="text-accent underline" to={`/approval/docs/${encodeURIComponent(r.doc_id)}`}>{r.doc_id}</Link> },
        { key: "f", header: "양식", render: (r) => r.form_name },
        { key: "ti", header: "제목", render: (r) => r.title },
        { key: "a", header: "처리", render: (r) => r.action },
      ]} />
  );
}

function AbsenceForm({ editing, reasons, today, maxDays, onSaved, onCancelEdit }: {
  editing: Mine | null; reasons: CodeRow[]; today: string; maxDays: number; onSaved: (msg: string) => void; onCancelEdit: () => void;
}) {
  const [from, setFrom] = useState(editing?.from_date ?? today);
  const [to, setTo] = useState(editing?.to_date ?? "");
  const [reason, setReason] = useState(editing?.reason ?? "");
  const [text, setText] = useState(editing?.reason_text ?? "");
  const [delegate, setDelegate] = useState<{ emp_no: string; label: string } | null>(
    editing?.delegate_emp_no ? { emp_no: editing.delegate_emp_no, label: editing.delegate_label ?? editing.delegate_emp_no } : null);
  const [prev, setPrev] = useState<Preview | null>(null);
  const [prevErr, setPrevErr] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  // 입력 칸을 바꿀 때마다 서버에 미리 묻는다: 막음·경고·대결 대기 건수(안내 구역)
  useEffect(() => {
    if (!from || !to || !delegate) { setPrev(null); setPrevErr(""); return; }
    let live = true;
    const t = setTimeout(() => {
      post<Preview>("al/my-absences/preview", { from_date: from, to_date: to, delegate_emp_no: delegate.emp_no, absence_seq: editing?.absence_seq })
        .then((r) => { if (live) { setPrev(r); setPrevErr(""); } })
        .catch((e) => { if (live) { setPrev(null); setPrevErr(errMsg(e)); } });
    }, 300);
    return () => { live = false; clearTimeout(t); };
  }, [from, to, delegate, editing?.absence_seq]);

  const blocked = (prev?.blocks.length ?? 0) > 0;
  const ready = !!from && !!to && !!reason && !!delegate;

  async function save() {
    setBusy(true); setErr("");
    try {
      const body = { from_date: from, to_date: to, reason, reason_text: text.trim() || undefined, delegate_emp_no: delegate!.emp_no };
      const r = await post<{ status: string; warnings: { message: string }[] }>(editing ? `al/my-absences/${editing.absence_seq}` : "al/my-absences", body);
      onSaved(`저장했습니다. (${r.status})${r.warnings?.length ? ` ${r.warnings.map((w) => w.message).join(" ")}` : ""}`);
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  }

  return (
    <div className="border border-line bg-ground p-3">
      <div className="mb-2 font-semibold">{editing ? `부재 고치기 (${editing.from_date} ~ ${editing.to_date})` : "새 부재"}</div>
      <div className="grid gap-x-6 md:grid-cols-2">
        <FormRow label="시작일" required><input className="inp" type="date" min={today} value={from} onChange={(e) => setFrom(e.target.value)} /></FormRow>
        <FormRow label="종료일" required hint={`시작일부터 ${maxDays}일 이내`}><input className="inp" type="date" min={from || today} value={to} onChange={(e) => setTo(e.target.value)} /></FormRow>
        <FormRow label="사유" required>
          <select className="inp" value={reason} onChange={(e) => setReason(e.target.value)}>
            <option value="">선택</option>
            {reasons.map((c) => <option key={c.code} value={c.name}>{c.name}</option>)}
          </select>
        </FormRow>
        <FormRow label="사유 설명" hint="대결자에게는 사유 구분만 보이고 설명은 보이지 않습니다."><input className="inp" maxLength={200} value={text} onChange={(e) => setText(e.target.value)} /></FormRow>
      </div>
      <FormRow label="대결자" required hint="같은 부서·위 부서의 파트장 이상이 먼저 나옵니다.">
        {delegate && (
          <div className="mb-1 flex items-center gap-2">
            <Badge tone="info">{delegate.label}</Badge>
            <button className="btn" onClick={() => setDelegate(null)}>바꾸기</button>
          </div>
        )}
        {!delegate && <EmpSearchBox fetcher={findCandidates} minChars={0} placeholder="이름, 부서 검색" onPick={(e) => setDelegate({ emp_no: e.emp_no, label: e.label })} />}
      </FormRow>

      <div className="mb-2 border border-line-soft bg-panel p-2" aria-live="polite">
        {prevErr && <div className="text-danger" role="alert">{prevErr}</div>}
        {prev?.blocks.map((b) => <div key={b.code + b.message} className="text-danger">막음: {b.message}</div>)}
        {prev?.warnings.map((w, i) => <div key={i} className="text-[#8a5a00]">경고: {warnText(w)}</div>)}
        {prev?.message && <div>{prev.message}</div>}
        {!prev && !prevErr && <div className="text-ink-2">기간과 대결자를 정하면 지금 내 차례인 문서가 어떻게 되는지 알려 드립니다.</div>}
        <div className="mt-1 text-[12px] text-ink-2">부재 중에도 본인이 직접 처리할 수 있습니다.</div>
      </div>
      {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
      <div className="flex justify-end gap-1.5">
        {editing && <button className="btn" onClick={onCancelEdit}>고치기 그만두기</button>}
        <button className="btn btn-primary" disabled={busy || !ready || blocked} onClick={() => void save()}>저장</button>
      </div>
    </div>
  );
}
