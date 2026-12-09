// P03-02 생산품목 선택 (03 5.3절). 시작 판정이 막힌 행도 고를 수 있다 — [시작]만 막힌다. 고르는 것만으로 작업지시 상태는 바뀌지 않는다.
import { useCallback, useEffect, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import { usePop } from "../context";
import type { PopDialogProps } from "../panels";
import { errMsg, getWorkOrders, selectWo, type WoListRow } from "./ppApi";
import { marks, mdhm, lateText, repText, startJudge } from "./logic";
import { reloadMain, usePpMain } from "./ppStore";
import { ErrorLine, Td, Th } from "./ui";

export function SelectWoDialog({ onClose }: PopDialogProps) {
  const { terminal } = usePop();
  const m = usePpMain();
  const [startable, setStartable] = useState(false);
  const [rows, setRows] = useState<WoListRow[] | null>(null);
  const [today, setToday] = useState("");
  const [pick, setPick] = useState<number | null>(m?.selected?.wo.wo_seq ?? null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setErr("");
    try { const r = await getWorkOrders(startable); setRows(r.rows); setToday(r.today); }
    catch (e) { setErr(errMsg(e)); setRows([]); }
  }, [startable]);
  useEffect(() => { void load(); }, [load]);

  const choose = async () => {
    if (pick === null) return;
    setBusy(true); setErr("");
    try { await selectWo(pick); await reloadMain(pick); onClose(); }
    catch (e) { setErr(errMsg(e)); setBusy(false); }
  };

  return (
    <Modal
      title="생산품목 선택"
      wide
      footer={<><BigButton onClick={onClose} disabled={busy}>닫기</BigButton><BigButton tone="primary" disabled={pick === null || busy} onClick={() => void choose()}>선택</BigButton></>}
    >
      <div className="mb-3 flex flex-wrap items-center gap-3 text-lg">
        <span>작업반 <b>{terminal.crew.name}</b></span>
        <span>오늘 <b>{today || terminal.today}</b></span>
        <span className="ml-auto flex gap-2">
          <BigButton tone={startable ? "neutral" : "primary"} onClick={() => setStartable(false)}>모두</BigButton>
          <BigButton tone={startable ? "primary" : "neutral"} onClick={() => setStartable(true)}>시작 가능만</BigButton>
        </span>
      </div>
      <ErrorLine msg={err} />
      {rows === null ? <div className="text-slate-500">불러오는 중입니다.</div> : rows.length === 0 ? <div className="text-slate-500">작업지시가 없습니다.</div> : (
        <div className="max-h-[60vh] overflow-auto">
          <table className="w-full border-collapse text-left">
            <thead className="sticky top-0">
              <tr><Th>순서</Th><Th>작업지시번호</Th><Th>상태</Th><Th>시작 판정</Th><Th>품명</Th><Th>공정·순서</Th><Th>예정</Th><Th>조업</Th><Th>늦음</Th><Th>표시</Th><Th>배정</Th><Th>LOT NO</Th><Th>열린</Th></tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const on = r.wo_seq === pick;
                return (
                  <tr
                    key={r.wo_seq}
                    onClick={() => setPick(r.wo_seq)}
                    className={`cursor-pointer ${on ? "bg-sky-100" : r.gray ? "bg-slate-100 text-slate-400" : "bg-white"}`}
                  >
                    <Td>{r.sort_no ?? ""}</Td>
                    <Td className="font-semibold">{r.erp_wo_no}</Td>
                    <Td>{r.status_name}</Td>
                    <Td className={r.start_ok ? "text-emerald-700" : "text-red-700"}>{startJudge(r)}</Td>
                    <Td>{r.disp_name ?? r.item_name ?? ""}</Td>
                    <Td>{[r.proc_name, r.route_name].filter(Boolean).join(" · ")}</Td>
                    <Td className="whitespace-nowrap">{mdhm(r.plan_start)}~{mdhm(r.plan_end)}</Td>
                    <Td>{r.plan_shift_name ?? ""}</Td>
                    <Td className="text-red-700">{lateText(r.late_name, r.late_days)}</Td>
                    <Td>{marks(r).join(" ")}</Td>
                    <Td>{r.assignee_rep ? repText(r.assignee_rep, r.assignee_others) : ""}</Td>
                    <Td>{r.lot_pending ? "채번 전" : r.lot_no ?? ""}</Td>
                    <Td className="text-center">{r.open_count || ""}</Td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Modal>
  );
}
