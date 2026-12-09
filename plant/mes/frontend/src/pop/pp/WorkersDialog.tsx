// P03-03 작업자 (03 5.4·7.3절). 대상: 고른 작업지시의 내 열린 실적. 없으면 "시작할 작업자" 준비 목록(시작 때 실적 작업자가 된다).
// 넣는 사람의 PIN은 받지 않는다. 한 사람은 한 시각에 열린 실적 하나에만 든다(다른 곳에 든 사람은 확인 창 뒤 거기서 뺀다).
import { useCallback, useEffect, useState } from "react";
import { BigButton } from "../BigButton";
import { Keypad } from "../Keypad";
import { Modal } from "../Modal";
import { usePop } from "../context";
import type { PopDialogProps } from "../panels";
import { errCode, errDetail, errMsg, getResultWorkers, getWorkerCandidates, workerAction, type Candidate, type WelderQual, type WorkerRow } from "./ppApi";
import { LEAVE_REASONS, busyMessage, hm, isLastWorker, type BusyDetail } from "./logic";
import { reloadMain, setReady, usePpState, type ReadyWorker } from "./ppStore";
import { ErrorLine, Td, Th, useConfirm } from "./ui";

const checkColor = (t: string | null) => (!t ? "" : t.includes("만료") ? "text-red-700" : t.includes("경고") ? "text-amber-700" : "text-slate-600");

/** 자격 상태 색: 만료·취소·자격없음 빨강, 만료임박 주황, 유효 초록 */
const qualColor = (st: string) => (st === "만료임박" ? "bg-amber-100 text-amber-800" : st === "유효" ? "bg-emerald-50 text-emerald-800" : "bg-red-100 text-red-700");

/** 용접사의 스탬프와 프로세스별 자격 상태(5.4절). 용접사가 아니면 아무것도 보이지 않는다. */
function WelderMark({ stamp, quals }: { stamp?: string; quals?: WelderQual[] }) {
  if (!stamp) return null;
  return (
    <div className="flex flex-wrap items-center gap-1 text-sm font-normal">
      <span className="text-slate-600">스탬프 {stamp}</span>
      {(quals ?? []).map((q) => (
        <span key={q.process ?? ""} className={`rounded px-1.5 ${qualColor(q.state_name)}`} title={q.expire_date ? `만료 ${q.expire_date}` : undefined}>
          {q.process} {q.state_name}{q.expire_date ? ` ~${q.expire_date.slice(5)}` : ""}
        </span>
      ))}
    </div>
  );
}

export function WorkersDialog({ onClose }: PopDialogProps) {
  const { worker } = usePop();
  const { main, ready } = usePpState();
  const sel = main?.selected ?? null;
  const resultSeq = sel?.result?.result_seq ?? null;
  const woSeq = sel?.wo.wo_seq ?? null;
  const ready_mode = resultSeq === null;

  const [rows, setRows] = useState<WorkerRow[]>([]);
  const [cands, setCands] = useState<Candidate[]>([]);
  const [list, setList] = useState<"" | "배정" | "명단">("");
  const [other, setOther] = useState<string | null>(null);
  const [leaving, setLeaving] = useState<WorkerRow | ReadyWorker | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirm, confirmNode] = useConfirm();

  const load = useCallback(async () => {
    setErr("");
    try {
      if (resultSeq !== null) { const r = await getResultWorkers(resultSeq); setRows(r.rows); setCands(r.candidates); }
      else if (woSeq !== null) setCands((await getWorkerCandidates(woSeq)).candidates);
    } catch (e) { setErr(errMsg(e)); }
  }, [resultSeq, woSeq]);
  useEffect(() => { void load(); }, [load]);

  // 준비 목록의 기본값: 로그인한 사람 하나
  const readyList: ReadyWorker[] = ready.length ? ready : [{ worker_seq: worker.worker_seq, emp_no: worker.emp_no, name: worker.name }];

  const activeRows = rows.filter((r) => !r.to_at);
  const activeSeqs = new Set(ready_mode ? readyList.map((r) => r.worker_seq) : activeRows.map((r) => r.worker_seq));
  const shown = cands.filter((c) => c.source === list && !activeSeqs.has(c.worker_seq));

  const act = async (body: Parameters<typeof workerAction>[1]) => {
    if (resultSeq === null) return;
    setBusy(true); setErr("");
    try {
      let b = body;
      for (let i = 0; i < 2; i += 1) {
        try { const r = await workerAction(resultSeq, b); setRows(r.rows); break; }
        catch (e) {
          const d = errDetail(e) as BusyDetail;
          if (errCode(e) === "worker_busy" && d.confirmable && !b.confirm_move) {
            if (!(await confirm(busyMessage(d), "빼고 넣기", "취소"))) return;
            b = { ...b, confirm_move: true };
            continue;
          }
          throw e;
        }
      }
      void reloadMain();
      void load();
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const addCand = async (c: Candidate) => {
    if (ready_mode) {
      setReady([...readyList, { worker_seq: c.worker_seq, emp_no: c.emp_no, name: c.worker_name, role: c.role_name ?? undefined }]);
      return;
    }
    await act({ action: "add", worker_seq: c.worker_seq, role: c.role_name ?? undefined });
  };
  const addOther = async (emp: string) => {
    setOther(null);
    if (!emp.trim()) return;
    if (ready_mode) {
      if (readyList.some((r) => r.emp_no === emp.trim())) { setErr("이미 들어 있는 사람입니다."); return; }
      setReady([...readyList, { emp_no: emp.trim(), name: `사번 ${emp.trim()}(다른 반)` }]);
      return;
    }
    await act({ action: "add", emp_no: emp.trim() });
  };
  const leave = async (reason: string) => {
    const who = leaving;
    setLeaving(null);
    if (!who) return;
    if (ready_mode) { setReady(readyList.filter((r) => r.emp_no !== who.emp_no)); return; }
    await act({ action: "remove", worker_seq: who.worker_seq, reason });
  };
  const askLeave = (who: WorkerRow | ReadyWorker) => {
    if (ready_mode ? readyList.length <= 1 : isLastWorker(rows)) { setErr("마지막 작업자는 뺄 수 없습니다. 작업을 끝내려면 [종료]를 누르십시오."); return; }
    setErr(""); setLeaving(who);
  };
  const setRep = async (seq: number | undefined) => {
    if (seq === undefined) return;
    if (ready_mode) { setReady([...readyList].sort((a, b) => (a.worker_seq === seq ? -1 : b.worker_seq === seq ? 1 : 0))); return; }
    await act({ action: "rep", worker_seq: seq });
  };

  if (!sel) {
    return <Modal title="작업자" onClose={onClose}>먼저 생산품목을 고르세요.</Modal>;
  }

  return (
    <Modal title="작업자" wide onClose={onClose}>
      {confirmNode}
      <div className="mb-3 text-lg">
        {ready_mode
          ? <>작업지시 <b>{sel.wo.erp_wo_no}</b> · 시작할 작업자 (시작하면 이 사람들이 실적의 작업자가 됩니다)</>
          : <>실적 <b>{sel.result?.result_no}</b> · 작업지시 {sel.wo.erp_wo_no}</>}
      </div>
      <ErrorLine msg={err} />

      {ready_mode ? (
        <table className="mb-4 w-full border-collapse">
          <thead><tr><Th>성명</Th><Th>사번</Th><Th>역할</Th><Th>대표</Th><Th></Th></tr></thead>
          <tbody>
            {readyList.map((r, i) => {
              const c = cands.find((x) => x.worker_seq === r.worker_seq);
              return (
                <tr key={r.emp_no}>
                  <Td className="font-semibold">{r.name}<WelderMark stamp={c?.stamp_no} quals={c?.quals} /></Td><Td>{r.emp_no}</Td><Td>{r.role ?? c?.role_name ?? ""}</Td>
                  <Td>{i === 0 ? "대표" : ""}</Td>
                  <Td className="flex gap-2">
                    {i !== 0 && r.worker_seq !== undefined && <BigButton className="min-h-12" onClick={() => void setRep(r.worker_seq)}>대표 지정</BigButton>}
                    <BigButton className="min-h-12" onClick={() => askLeave(r)}>빼기</BigButton>
                  </Td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : (
        <div className="mb-4 max-h-72 overflow-auto">
          <table className="w-full border-collapse">
            <thead className="sticky top-0"><tr><Th>성명</Th><Th>사번</Th><Th>역할</Th><Th>대표</Th><Th>시작</Th><Th>빠진</Th><Th>작업시간(분)</Th><Th>다른 반</Th><Th>자격</Th><Th></Th></tr></thead>
            <tbody>
              {rows.map((r) => {
                const c = cands.find((x) => x.worker_seq === r.worker_seq);
                const gone = !!r.to_at;
                return (
                  <tr key={`${r.serl}-${r.worker_seq}`} className={gone ? "text-slate-400" : ""}>
                    <Td className="font-semibold">{r.worker_name}<WelderMark stamp={r.stamp_no ?? c?.stamp_no} quals={r.quals ?? c?.quals} /></Td><Td>{r.emp_no}</Td><Td>{r.role_name ?? ""}</Td>
                    <Td>{r.is_rep && !gone ? "대표" : ""}</Td><Td>{hm(r.from_at)}</Td><Td>{gone ? `${hm(r.to_at)}${r.leave_reason ? ` (${r.leave_reason})` : ""}` : ""}</Td>
                    <Td>{r.work_min ?? ""}</Td><Td>{r.other_crew ? "다른 반" : ""}</Td>
                    <Td className={checkColor(c?.check_result_name ?? null)}>{c?.check_result_name ?? ""}</Td>
                    <Td className="flex gap-2">
                      {!gone && !r.is_rep && <BigButton className="min-h-12" disabled={busy} onClick={() => void setRep(r.worker_seq)}>대표 지정</BigButton>}
                      {!gone && <BigButton className="min-h-12" disabled={busy} onClick={() => askLeave(r)}>빼기</BigButton>}
                    </Td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <div className="flex flex-wrap gap-2">
        <BigButton tone={list === "배정" ? "primary" : "neutral"} onClick={() => setList(list === "배정" ? "" : "배정")}>배정 인원에서 추가</BigButton>
        <BigButton tone={list === "명단" ? "primary" : "neutral"} onClick={() => setList(list === "명단" ? "" : "명단")}>작업반 명단에서 추가</BigButton>
        <BigButton onClick={() => setOther("")}>다른 반 작업자</BigButton>
      </div>
      {list && (
        <div className="mt-3 flex max-h-56 flex-wrap gap-2 overflow-auto">
          {shown.length === 0 ? <span className="text-slate-500">추가할 사람이 없습니다.</span> : shown.map((c) => (
            <BigButton key={c.worker_seq} disabled={busy} onClick={() => void addCand(c)} className="text-left">
              <div>{c.worker_name} <span className="text-base font-normal text-slate-500">{c.emp_no}{c.role_name ? ` · ${c.role_name}` : ""}</span></div>
              {c.check_result_name && <div className={`text-sm font-normal ${checkColor(c.check_result_name)}`}>{c.check_result_name}</div>}
              <WelderMark stamp={c.stamp_no} quals={c.quals} />
              {c.busy.length > 0 && <div className="text-sm font-normal text-amber-700">{c.busy[0].term_no ?? ""} {c.busy[0].result_no} 작업 중</div>}
            </BigButton>
          ))}
        </div>
      )}

      {other !== null && (
        <Modal title="다른 반 작업자" footer={<BigButton onClick={() => setOther(null)}>취소</BigButton>}>
          <div className="flex justify-center"><Keypad label="사번" value={other} onChange={setOther} maxLength={12} onEnter={() => void addOther(other)} /></div>
        </Modal>
      )}
      {leaving && (
        <Modal title="빼기 사유" footer={<BigButton onClick={() => setLeaving(null)}>취소</BigButton>}>
          <div className="mb-3">{"worker_name" in leaving ? leaving.worker_name : leaving.name}을(를) 뺍니다. 사유를 고르십시오.</div>
          <div className="flex flex-wrap gap-2">{LEAVE_REASONS.map((r) => <BigButton key={r} onClick={() => void leave(r)}>{r}</BigButton>)}</div>
        </Modal>
      )}
    </Modal>
  );
}
