// P03-11 실적 정정·취소 (03 5.12·7.8절). ctx = { result_seq }.
// 정정 권한이 반장에게만 있는 경우(확인된 실적·남의 실적·지난 근무일)는 서버가 403 need_foreman을 주고, 이 창이 반장 확인(사번 + PIN) 뒤 토큰을 실어 다시 보낸다.
import { useEffect, useState } from "react";
import { BigButton } from "../BigButton";
import { Keypad } from "../Keypad";
import { Modal } from "../Modal";
import type { PopDialogProps } from "../panels";
import { cancelResult, editResult, errCode, errDetail, errMsg, getResult, type EditBody, type ResultDetail } from "./ppApi";
import { fromLocalInput, hm, qtyText, toLocalInput } from "./logic";
import { reloadMain } from "./ppStore";
import { useStopReasons } from "./codesStore";
import { DefectDialog, ErrorLine, InfoLine, NumField, TextField, useForeman } from "./ui";

interface WDraft { worker_seq: number; emp_no: string; name: string; role: string | null; from: string; to: string; is_rep: boolean; leave_reason: string | null }
interface SDraft { stop_reason: string; from: string; to: string; memo: string }

const dt = "h-12 rounded-lg border-2 border-slate-400 bg-white px-2 text-lg";

export function EditDialog({ ctx, onClose }: PopDialogProps) {
  const id = Number(ctx?.result_seq ?? 0);
  const stopReasons = useStopReasons();
  const [d, setD] = useState<ResultDetail | null>(null);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [worked, setWorked] = useState(false);
  const [workers, setWorkers] = useState<WDraft[]>([]);
  const [stops, setStops] = useState<SDraft[]>([]);
  const [wDirty, setWDirty] = useState(false);
  const [sDirty, setSDirty] = useState(false);
  const [good, setGood] = useState("");
  const [bad, setBad] = useState("");
  const [defect, setDefect] = useState("");
  const [proc, setProc] = useState(false);
  const [remark, setRemark] = useState("");
  const [reason, setReason] = useState("");
  const [cancelReason, setCancelReason] = useState("");
  const [addEmp, setAddEmp] = useState<string | null>(null);
  const [defectOpen, setDefectOpen] = useState(false);
  const [err, setErr] = useState("");
  const [done, setDone] = useState("");
  const [busy, setBusy] = useState(false);
  const [askForeman, foremanNode] = useForeman();

  useEffect(() => {
    let alive = true;
    getResult(id).then((r) => {
      if (!alive) return;
      setD(r);
      setStart(toLocalInput(r.start_at)); setEnd(toLocalInput(r.end_at)); setWorked(!!r.worked_break);
      setWorkers(r.workers.map((w) => ({ worker_seq: w.worker_seq, emp_no: w.emp_no, name: w.worker_name, role: w.role, from: toLocalInput(w.from_at), to: toLocalInput(w.to_at), is_rep: w.is_rep, leave_reason: w.leave_reason })));
      setStops(r.stops.map((s) => ({ stop_reason: s.stop_reason ?? s.stop_reason_name, from: toLocalInput(s.from_at), to: toLocalInput(s.to_at), memo: s.memo ?? "" })));
      setGood(r.good_qty ?? ""); setBad(r.bad_qty ?? ""); setDefect(r.defect_type_cd ?? ""); setProc(!!r.is_proc_done); setRemark(r.remark ?? "");
    }).catch((e) => { if (alive) setErr(errMsg(e)); });
    return () => { alive = false; };
  }, [id]);

  /** 바뀐 칸만 담은 정정 요청. 바뀐 것이 없으면 null */
  const build = (): EditBody | null => {
    if (!d) return null;
    const b: EditBody = { reason: reason.trim() };
    let n = 0;
    const s0 = toLocalInput(d.start_at), e0 = toLocalInput(d.end_at);
    if (start !== s0) { const v = fromLocalInput(start); if (v) { b.start_at = v; n += 1; } }
    if (end !== e0 && end) { const v = fromLocalInput(end); if (v) { b.end_at = v; n += 1; } }
    if (worked !== !!d.worked_break) { b.worked_break = worked; n += 1; }
    if (wDirty) { b.workers = workers.map((w) => ({ worker_seq: w.worker_seq || undefined, emp_no: w.worker_seq ? undefined : w.emp_no, role: w.role ?? undefined, from_at: fromLocalInput(w.from) ?? undefined, to_at: w.to ? fromLocalInput(w.to) : null, is_rep: w.is_rep, leave_reason: w.leave_reason ?? undefined })); n += 1; }
    if (sDirty) { b.stops = stops.map((s) => ({ stop_reason: s.stop_reason, from_at: fromLocalInput(s.from) ?? "", to_at: s.to ? fromLocalInput(s.to) : null, memo: s.memo || undefined })); n += 1; }
    if (qtyText(good || "0") !== qtyText(d.good_qty ?? "0") || qtyText(bad || "0") !== qtyText(d.bad_qty ?? "0") || defect !== (d.defect_type_cd ?? "")) {
      b.good_qty = qtyText(good || "0"); b.bad_qty = qtyText(bad || "0"); if (defect) b.defect_type_cd = defect; n += 1;
    }
    if (proc !== !!d.is_proc_done) { b.is_proc_done = proc; n += 1; }
    if (remark !== (d.remark ?? "")) { b.remark = remark; n += 1; }
    return n === 0 ? null : b;
  };

  /** 요청을 보내고 `need_foreman`이면 반장 확인 뒤 한 번 더 보낸다 */
  const send = async <T,>(fn: (token?: string) => Promise<T>): Promise<T | null> => {
    let token: string | undefined;
    for (let i = 0; i < 2; i += 1) {
      try { return await fn(token); }
      catch (e) {
        if (errCode(e) === "need_foreman" && !token) {
          const x = errDetail(e);
          const t = await askForeman(String(x.func_cd ?? "PP.EDIT.CREW"), String(x.ref ?? `result:${id}`), "반장 확인 — 정정·취소");
          if (!t) return null;
          token = t; continue;
        }
        throw e;
      }
    }
    return null;
  };

  const save = async () => {
    setErr("");
    if (!reason.trim()) { setErr("정정 사유를 넣으십시오."); return; }
    const b = build();
    if (!b) { setErr("바뀐 칸이 없습니다."); return; }
    setBusy(true);
    try {
      const r = await send((t) => editResult(id, { ...b, confirm_token: t }));
      if (r) { setDone(`정정했습니다. (통지 순번 ${r.seq_no})${r.warnings.length ? ` ${r.warnings.join(" ")}` : ""}`); void reloadMain(); }
    } catch (e) { setErr(overlapText(e)); } finally { setBusy(false); }
  };
  const cancel = async () => {
    setErr("");
    if (!cancelReason.trim()) { setErr("취소 사유를 넣으십시오."); return; }
    setBusy(true);
    try {
      const r = await send((t) => cancelResult(id, { reason: cancelReason.trim(), confirm_token: t }));
      if (r) { setDone(`실적 ${r.result_no}을(를) 취소했습니다.${r.warnings.length ? ` ${r.warnings.join(" ")}` : ""}`); void reloadMain(); }
    } catch (e) {
      const x = errDetail(e);
      const linked = (x.linked ?? []) as { label: string; count: number }[];
      setErr(errMsg(e) + (linked.length ? ` (${linked.map((l) => `${l.label} ${l.count}건`).join(", ")})` : ""));
    } finally { setBusy(false); }
  };

  if (!d) return <Modal title="실적 정정·취소" onClose={onClose}>{err ? <ErrorLine msg={err} /> : "불러오는 중입니다."}</Modal>;
  if (done) return <Modal title="실적 정정·취소" onClose={onClose}><InfoLine msg={done} /></Modal>;

  return (
    <Modal
      title={`실적 정정·취소 — ${d.result_no}`}
      wide
      footer={<>
        <BigButton onClick={onClose} disabled={busy}>닫기</BigButton>
        <BigButton tone="danger" disabled={busy} onClick={() => void cancel()}>실적 취소</BigButton>
        <BigButton tone="primary" disabled={busy} onClick={() => void save()}>정정 저장</BigButton>
      </>}
    >
      <div className="mb-3 grid grid-cols-2 gap-x-6 text-lg md:grid-cols-4">
        <div>작업지시 <b>{d.erp_wo_no}</b></div><div>상태 <b>{d.status_name}</b></div><div>종료구분 <b>{d.close_kind_name ?? "—"}</b></div>
        <div>반장 확인 <b>{d.confirmed_by_name ?? "—"}</b></div><div>통지 순번 <b>{d.seq_no ?? "—"}</b></div><div>송신 <b>{d.send_state_name ?? "—"}</b></div>
        <div>묶인 기록 <b>{d.linked_count}건</b></div><div>투입 <b>{d.input_count}건</b></div>
      </div>
      <ErrorLine msg={err} />
      {foremanNode}

      <div className="mb-3 flex flex-wrap items-end gap-3">
        <label className="block"><span className="mb-1 block text-base font-semibold text-slate-600">시작 시각</span><input type="datetime-local" className={dt} value={start} onChange={(e) => setStart(e.target.value)} /></label>
        <label className="block"><span className="mb-1 block text-base font-semibold text-slate-600">종료 시각</span><input type="datetime-local" className={dt} value={end} onChange={(e) => setEnd(e.target.value)} /></label>
        <label className="flex h-12 items-center gap-2 text-lg"><input type="checkbox" className="h-7 w-7" checked={worked} onChange={(e) => setWorked(e.target.checked)} />휴게 중에도 작업함</label>
      </div>

      <div className="mb-3">
        <div className="mb-1 flex items-center gap-3 text-lg font-bold">작업자
          <BigButton className="min-h-12" onClick={() => setAddEmp("")}>추가</BigButton>
        </div>
        {workers.map((w, i) => (
          <div key={`${w.emp_no}-${i}`} className="mb-1 flex flex-wrap items-center gap-2">
            <span className="w-40 text-lg font-semibold">{w.name}{w.is_rep ? "(대표)" : ""}{w.role ? ` · ${w.role}` : ""}</span>
            <input type="datetime-local" className={dt} value={w.from} onChange={(e) => { setWorkers(workers.map((x, j) => (j === i ? { ...x, from: e.target.value } : x))); setWDirty(true); }} />
            <input type="datetime-local" className={dt} value={w.to} onChange={(e) => { setWorkers(workers.map((x, j) => (j === i ? { ...x, to: e.target.value } : x))); setWDirty(true); }} />
            <BigButton className="min-h-12" disabled={workers.length <= 1} onClick={() => { setWorkers(workers.filter((_, j) => j !== i)); setWDirty(true); }}>빼기</BigButton>
          </div>
        ))}
      </div>

      <div className="mb-3">
        <div className="mb-1 flex items-center gap-3 text-lg font-bold">정지
          <BigButton className="min-h-12" onClick={() => { setStops([...stops, { stop_reason: (stopReasons[0]?.name ?? ""), from: start, to: end, memo: "" }]); setSDirty(true); }}>추가</BigButton>
        </div>
        {stops.length === 0 && <div className="text-slate-500">정지가 없습니다.</div>}
        {stops.map((s, i) => (
          <div key={i} className="mb-1 flex flex-wrap items-center gap-2">
            <select className={dt} value={s.stop_reason} onChange={(e) => { setStops(stops.map((x, j) => (j === i ? { ...x, stop_reason: e.target.value } : x))); setSDirty(true); }}>
              {Array.from(new Set([s.stop_reason, ...stopReasons.map((r) => r.name)])).map((r) => <option key={r} value={r}>{r}</option>)}
            </select>
            <input type="datetime-local" className={dt} value={s.from} onChange={(e) => { setStops(stops.map((x, j) => (j === i ? { ...x, from: e.target.value } : x))); setSDirty(true); }} />
            <input type="datetime-local" className={dt} value={s.to} onChange={(e) => { setStops(stops.map((x, j) => (j === i ? { ...x, to: e.target.value } : x))); setSDirty(true); }} />
            <BigButton className="min-h-12" onClick={() => { setStops(stops.filter((_, j) => j !== i)); setSDirty(true); }}>빼기</BigButton>
          </div>
        ))}
      </div>

      <div className="mb-3 flex flex-wrap items-center gap-3">
        <NumField label="양품" value={good} onChange={setGood} />
        <NumField label="불량" value={bad} onChange={setBad} />
        <BigButton onClick={() => setDefectOpen(true)}>불량유형{defect ? ` ${defect}` : ""}</BigButton>
        <label className="flex h-12 items-center gap-2 text-lg"><input type="checkbox" className="h-7 w-7" checked={proc} onChange={(e) => setProc(e.target.checked)} />공정완료</label>
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        <TextField label="비고" value={remark} onChange={setRemark} />
        <TextField label="정정 사유 (필수)" value={reason} onChange={setReason} />
        <TextField label="취소 사유 (실적 취소 때 필수)" value={cancelReason} onChange={setCancelReason} />
      </div>
      <div className="mt-2 text-base text-slate-500">고칠 수 없는 칸: 작업지시, 작업반, 실적번호. 작업일은 시작 시각을 따라 다시 계산됩니다. 시작 {hm(d.start_at)}</div>

      {addEmp !== null && (
        <Modal title="작업자 추가" footer={<BigButton onClick={() => setAddEmp(null)}>취소</BigButton>}>
          <div className="flex justify-center">
            <Keypad label="사번" value={addEmp} maxLength={12} onChange={setAddEmp} onEnter={() => {
              const emp = addEmp.trim();
              setAddEmp(null);
              if (!emp || workers.some((w) => w.emp_no === emp)) return;
              setWorkers([...workers, { worker_seq: 0, emp_no: emp, name: `사번 ${emp}`, role: null, from: start, to: end, is_rep: false, leave_reason: null }]);
              setWDirty(true);
            }} />
          </div>
        </Modal>
      )}
      {defectOpen && <DefectDialog value={defect} onClose={() => setDefectOpen(false)} onDone={(v) => { setDefect(v); setDefectOpen(false); }} />}
    </Modal>
  );
}

/** 시각 겹침(`worker_busy`의 `overlaps`)과 그 밖의 오류 문구 */
function overlapText(e: unknown): string {
  const x = errDetail(e);
  const o = (x.overlaps ?? []) as { worker_name: string; result_no: string }[];
  return errMsg(e) + (o.length ? ` (${o.map((v) => `${v.worker_name}: ${v.result_no}`).join(", ")})` : "");
}
