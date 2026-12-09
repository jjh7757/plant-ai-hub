// P03-06 실적등록 탭 (03 5.7·7.2·7.6·7.7절): 열린 작업 카드, 수량 영역, [시작]·[종료]·[시작취소], 종료 확인 창.
// 수량 규칙은 서버가 정한다(decide_qty). 이 화면은 입력을 만들고 틀린 입력을 미리 알리는 것까지다(logic.ts buildClose).
import { useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import { usePop } from "../context";
import { NumPad } from "../mt/NumPad";
import {
  closeResult, errCode, errDetail, errMsg, procDoneCheck, startCancel, startResult,
  type CloseBody, type OpenCard, type ProcDoneCheck, type StartBody,
} from "./ppApi";
import {
  buildClose, busyMessage, endBackChoices, hm, minText, minusMinutes, outputOf, overPlan, pausedText, pctText, progressText, repText, showQty, startWarn,
  type BusyDetail, type Pending,
} from "./logic";
import { reloadMain, setReady, usePpState } from "./ppStore";
import { DefectDialog, ErrorLine, InfoLine, TextField, useConfirm, useForeman } from "./ui";

const BAD_WARN = "불량으로 공정을 끝내면 ERP가 이 작업지시를 완료로 바꾸지 않습니다. 보수할 불량은 [부적합관리]로 처리하십시오.";

interface LotPick { lots: { prod_lot_seq: number; lot_no: string; qty: string; is_default: boolean }[]; resolve: (v: number | null) => void }

export function ResultTab() {
  const { worker } = usePop();
  const { main, ready } = usePpState();
  const sel = main?.selected ?? null;
  const res = sel?.result ?? null;
  const output = outputOf(main?.crew?.output_kind_name);
  const canProcDone = worker.funcs.includes("PP.PROC_DONE");

  const [pending, setPending] = useState<Pending>(null);
  const [defect, setDefect] = useState("");
  const [good, setGood] = useState("");
  const [bad, setBad] = useState("");
  const [procDone, setProcDone] = useState(false);
  const [field, setField] = useState<"good" | "bad">("good");
  const [defectOpen, setDefectOpen] = useState(false);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);
  const [blockMsg, setBlockMsg] = useState("");
  const [lotPick, setLotPick] = useState<LotPick | null>(null);
  const [closeCheck, setCloseCheck] = useState<ProcDoneCheck | null>(null);
  const [confirm, confirmNode] = useConfirm();
  const [askForeman, foremanNode] = useForeman();

  const resetQty = () => { setPending(null); setDefect(""); setGood(""); setBad(""); setProcDone(false); };

  if (!sel) return <div className="text-slate-400">생산품목을 고르세요.</div>;
  const { wo, qty, buttons } = sel;

  // ------------------------------------------------------------ 시작
  const start = async () => {
    setErr(""); setInfo("");
    const warn = startWarn(buttons.start.confirm);
    if (warn && !(await confirm(`${warn}\n시작합니까?`, "시작", "취소"))) return;
    let body: StartBody = { wo_seq: wo.wo_seq };
    const others = ready.filter((r) => r.worker_seq !== worker.worker_seq);
    if (others.length > 0) {
      body.workers = ready.map((r) => (r.worker_seq !== undefined ? { worker_seq: r.worker_seq, role: r.role } : { emp_no: r.emp_no, role: r.role }));
      body.rep_worker_seq = ready[0]?.worker_seq ?? worker.worker_seq;
    }
    setBusy(true);
    try {
      for (let i = 0; i < 6; i += 1) {
        try {
          const r = await startResult(body);
          setInfo(r.existing ? "이미 든 열린 작업을 보입니다." : `${r.result_no} 작업을 시작했습니다.${r.warnings.length ? ` ${r.warnings.join(" ")}` : ""}`);
          setReady([]);
          await reloadMain();
          return;
        } catch (e) {
          const code = errCode(e), d = errDetail(e);
          if (code === "confirm_required" && d.kind === "overtime") {
            if (!(await confirm("조업 시간이 아닙니다. 잔업으로 시작합니까?", "잔업으로 시작", "취소"))) return;
            body = { ...body, confirm_overtime: true }; continue;
          }
          if (code === "confirm_required" && d.kind === "lot") {
            const pick = await new Promise<number | null>((resolve) => setLotPick({ lots: (d.lots ?? []) as LotPick["lots"], resolve }));
            setLotPick(null);
            if (pick === null) return;
            body = { ...body, prod_lot_seq: pick }; continue;
          }
          if (code === "worker_busy" && (d as BusyDetail).confirmable) {
            if (!(await confirm(busyMessage(d as BusyDetail), "빼고 넣기", "취소"))) return;
            body = { ...body, confirm_move: true }; continue;
          }
          if (code === "cannot_start") { setBlockMsg(String(d.message ?? errMsg(e))); return; }
          setErr(errMsg(e)); return;
        }
      }
    } finally { setBusy(false); }
  };

  // ------------------------------------------------------------ 시작취소
  const cancelStart = async () => {
    if (!res) return;
    if (!(await confirm("시작을 취소합니까? 이 실적은 없던 것이 됩니다.", "시작취소", "아니오"))) return;
    setBusy(true); setErr(""); setInfo("");
    try {
      let token: string | undefined;
      for (let i = 0; i < 2; i += 1) {
        try { await startCancel(res.result_seq, { confirm_token: token }); setInfo("시작을 취소했습니다."); resetQty(); await reloadMain(); return; }
        catch (e) {
          if (errCode(e) === "need_foreman" && !token) {
            const d = errDetail(e);
            const t = await askForeman(String(d.func_cd ?? "PP.EDIT.CREW"), String(d.ref ?? `result:${res.result_seq}`), "반장 확인 — 시작취소");
            if (!t) return;
            token = t; continue;
          }
          throw e;
        }
      }
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  // ------------------------------------------------------------ 종료
  const openClose = async () => {
    if (!res) return;
    setErr(""); setInfo("");
    const c = buildClose({ output, isProcDone: procDone, good, bad, defect, pending });
    if (!c.ok) { setErr(c.message ?? ""); return; }
    setBusy(true);
    try {
      setCloseCheck(await procDoneCheck({ wo: wo.wo_seq, result: res.result_seq, good_qty: c.body.good_qty, bad_qty: c.body.bad_qty, defect_type_cd: c.body.defect_type_cd }));
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const nBad = Number(bad || 0);
  const over = output === "선입선출" && overPlan(qty.plan_qty, qty.good_qty, qty.bad_qty, good, bad);
  const active = field === "good" ? good : bad;
  const setActive = (v: string) => (field === "good" ? setGood(v) : setBad(v));
  const lockQty = output === "단품";

  return (
    <div className="grid grid-cols-1 gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)]">
      {confirmNode}{foremanNode}
      <section className="space-y-2">
        {res ? <Card c={res} /> : <div className="text-slate-500">이 작업지시에 내가 든 열린 작업이 없습니다.</div>}
        <ErrorLine msg={err} /><InfoLine msg={info} />
        <div className="flex flex-wrap gap-2">
          <BigButton tone="primary" disabled={!buttons.start.enabled || busy} onClick={() => void start()}>시작</BigButton>
          <BigButton tone="danger" disabled={!buttons.close.enabled || busy} onClick={() => void openClose()}>종료</BigButton>
          <BigButton disabled={!res || busy} onClick={() => void cancelStart()}>시작취소</BigButton>
        </div>
        {!buttons.start.enabled && !res && buttons.start.reason && <div className="text-base text-amber-800">시작할 수 없음: {buttons.start.reason}</div>}
        {res && !buttons.close.enabled && buttons.close.reason && <div className="text-base text-amber-800">{buttons.close.reason}</div>}
      </section>

      <section className="space-y-2">
        <div className="flex flex-wrap gap-x-5 text-lg font-semibold">
          <span>계획 {showQty(qty.plan_qty)}</span><span>양품 {showQty(qty.good_qty)}</span><span>불량 {showQty(qty.bad_qty)}</span><span>진행률 {pctText(qty.progress_pct)}</span>
          {qty.panel_progress && <span className="text-sky-800">{progressText(qty.panel_progress)}</span>}
        </div>
        {lockQty ? (
          <div className="space-y-2">
            <div className="text-lg">
              이번 실적:{" "}
              {pending === null ? <span className="text-slate-500">수량 칸은 잠겨 있습니다 — [양품등록] 또는 [불량등록]</span>
                : pending.kind === "good" ? <b>양품 등록 (공정완료)</b> : <b className="text-red-700">불량 1 등록 (공정완료) · 불량코드 {pending.defect}</b>}
            </div>
            <div className="flex flex-wrap gap-2">
              <BigButton disabled={!res || !canProcDone} title={canProcDone ? "" : "공정완료는 반장·검사원이 합니다 — 관리자호출"} onClick={() => setPending({ kind: "good" })}>양품등록</BigButton>
              <BigButton disabled={!res || !canProcDone} onClick={() => setDefectOpen(true)}>불량코드{defect ? ` ${defect}` : ""}</BigButton>
              <BigButton disabled={!res || !canProcDone || !defect} onClick={() => setPending({ kind: "bad", defect })}>불량등록</BigButton>
              <BigButton tone="ghost" disabled={pending === null && !defect} onClick={resetQty}>선택취소</BigButton>
            </div>
            {!canProcDone && <div className="text-base text-slate-500">공정완료는 반장·검사원이 합니다 — 관리자호출</div>}
            {pending?.kind === "bad" && <div className="text-base font-semibold text-amber-800">{BAD_WARN}</div>}
          </div>
        ) : (
          <div className="flex flex-wrap items-start gap-4">
            <div className="space-y-2">
              <button type="button" onClick={() => setField("good")} className={`block h-16 w-48 rounded-lg border-2 px-3 text-left text-2xl ${field === "good" ? "border-sky-600 bg-sky-50" : "border-slate-300"}`}>양품 {good || "0"}</button>
              <button type="button" onClick={() => setField("bad")} className={`block h-16 w-48 rounded-lg border-2 px-3 text-left text-2xl ${field === "bad" ? "border-sky-600 bg-sky-50" : "border-slate-300"}`}>불량 {bad || "0"}</button>
              {nBad > 0 && <BigButton className="w-48" onClick={() => setDefectOpen(true)}>불량코드{defect ? ` ${defect}` : ""}</BigButton>}
              {canProcDone && (
                <label className="flex h-14 w-48 items-center gap-2 text-xl"><input type="checkbox" className="h-7 w-7" checked={procDone} onChange={(e) => setProcDone(e.target.checked)} />공정완료</label>
              )}
              <BigButton tone="ghost" className="w-48" disabled={!good && !bad && !defect && !procDone} onClick={resetQty}>선택취소</BigButton>
            </div>
            <NumPad value={active} onChange={setActive} />
            {over && <div className="w-full text-base font-semibold text-red-700">양품·불량 누계가 지시수량({showQty(qty.plan_qty)})을 넘습니다.</div>}
            {nBad > 0 && <div className="w-full text-base font-semibold text-amber-800">{BAD_WARN}</div>}
          </div>
        )}
      </section>

      {defectOpen && <DefectDialog value={defect} proc={sel?.wo.proc_cd} onClose={() => setDefectOpen(false)} onDone={(v) => { setDefect(v); if (pending?.kind === "bad") setPending({ kind: "bad", defect: v }); setDefectOpen(false); }} />}
      {blockMsg && <Modal title="시작할 수 없습니다" onClose={() => setBlockMsg("")}><div className="whitespace-pre-line">{blockMsg}</div></Modal>}
      {lotPick && (
        <Modal title="생산 Lot 선택" footer={<BigButton onClick={() => lotPick.resolve(null)}>취소</BigButton>}>
          <div className="mb-2">이 생산계획에 생산중 Lot이 둘 이상입니다. 고르십시오.</div>
          <div className="flex flex-col gap-2">
            {lotPick.lots.map((l) => <BigButton key={l.prod_lot_seq} tone={l.is_default ? "primary" : "neutral"} onClick={() => lotPick.resolve(l.prod_lot_seq)}>{l.lot_no} · {l.qty}</BigButton>)}
          </div>
        </Modal>
      )}
      {closeCheck && res && (
        <CloseDialog
          res={res}
          check={closeCheck}
          output={output}
          canProcDone={canProcDone}
          init={{ pending, defect, good, bad, procDone }}
          planQty={qty.plan_qty}
          onClose={() => setCloseCheck(null)}
          onSaved={(msg) => { setCloseCheck(null); resetQty(); setInfo(msg); void reloadMain(); }}
        />
      )}
    </div>
  );
}

function Card({ c }: { c: OpenCard }) {
  return (
    <div className={`rounded-lg border-2 p-3 text-lg ${c.paused ? "border-amber-500 bg-amber-50" : "border-sky-600 bg-sky-50"}`}>
      <div className="text-xl font-bold">실적 {c.result_no}</div>
      <div>시작 {hm(c.start_at)} · 경과 {minText(c.elapsed_min)}{c.is_overtime ? " · 잔업" : ""}</div>
      <div>작업자 {repText(c.rep_name, c.others)} · 단말 {c.term_no ?? ""}</div>
      {c.paused && <div className="font-bold text-amber-800">{pausedText(c)}</div>}
    </div>
  );
}

// ---------------------------------------------------------------- 종료 확인 창

interface CloseInit { pending: Pending; defect: string; good: string; bad: string; procDone: boolean }

function CloseDialog({ res, check, output, canProcDone, init, planQty, onClose, onSaved }: {
  res: OpenCard; check: ProcDoneCheck; output: "단품" | "선입선출"; canProcDone: boolean; init: CloseInit; planQty: string; onClose: () => void; onSaved: (msg: string) => void;
}) {
  const calc = check.calc;
  const forced = init.pending !== null; // 단품 [양품등록]·[불량등록]은 공정완료가 따라온다
  const [procDone, setProcDone] = useState(forced || init.procDone);
  const [back, setBack] = useState(0);
  const [worked, setWorked] = useState(calc?.worked_break ?? false);
  const [remark, setRemark] = useState("");
  const [err, setErr] = useState("");
  const [lists, setLists] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  const procOn = procDone || forced;
  const procBlocked = procOn && !check.ok;
  const built = buildClose({ output, isProcDone: procOn, good: init.good, bad: init.bad, defect: init.defect, pending: init.pending });

  const save = async () => {
    if (!built.ok) { setErr(built.message ?? ""); return; }
    setBusy(true); setErr(""); setLists([]);
    const body: CloseBody = { ...built.body, worked_break: worked };
    if (back > 0 && calc) body.end_at = minusMinutes(calc.end_at, back);
    if (remark.trim()) body.remark = remark.trim();
    try {
      const r = await closeResult(res.result_seq, body);
      onSaved(`${r.result_no} 작업을 종료했습니다.${r.warnings.length ? ` ${r.warnings.join(" ")}` : ""}`);
    } catch (e) {
      setErr(errMsg(e));
      const d = errDetail(e);
      const code = errCode(e);
      if (code === "proc_done_blocked") setLists((d.reasons ?? []) as string[]);
      else if (code === "panel_blocked") setLists((d.messages ?? []) as string[]);
      setBusy(false);
    }
  };

  const reasons = [...check.reasons, ...check.panels.flatMap((p) => (p.can_proc_done ? [] : p.messages)), ...(check.weld && !check.weld.done && check.weld.message ? [check.weld.message] : [])];
  const uniq = Array.from(new Set(reasons));
  const over = output === "선입선출" && overPlan(planQty, "0", "0", init.good, init.bad);

  return (
    <Modal
      title="종료 확인"
      wide
      footer={<><BigButton onClick={onClose} disabled={busy}>돌아가기</BigButton><BigButton tone="danger" disabled={busy || !built.ok || procBlocked} onClick={() => void save()}>저장</BigButton></>}
    >
      <ErrorLine msg={err} />
      {lists.length > 0 && <ul className="mb-2 list-disc pl-6 text-lg text-red-700">{lists.map((t) => <li key={t}>{t}</li>)}</ul>}
      {!built.ok && <ErrorLine msg={built.message ?? ""} />}
      {calc ? (
        <div className="grid grid-cols-2 gap-x-6 gap-y-1 text-xl md:grid-cols-3">
          <div>시작 <b>{hm(calc.start_at)}</b></div>
          <div>종료 <b>{hm(back > 0 ? minusMinutes(calc.end_at, back) : calc.end_at)}</b></div>
          <div>휴게 <b>{calc.break_min}분</b></div>
          <div>정지 <b>{calc.stop_min}분</b></div>
          <div>작업시간 <b>{calc.work_min}분</b></div>
          <div>작업인원 <b>{calc.worker_cnt}명</b></div>
          <div>작업공수 <b>{calc.labor_hr}</b></div>
          <div>LotNo <b>{calc.lot_no ?? "—"}</b></div>
          <div>산출유형 <b>{calc.output_kind_name ?? output}</b></div>
        </div>
      ) : <div className="text-slate-500">작업시간 계산을 받지 못했습니다.</div>}
      {calc && (
        <div className="mt-3">
          <div className="mb-1 text-base font-semibold text-slate-600">종료 시각 (지금부터 {calc.close_back_min}분 앞까지 당길 수 있습니다)</div>
          <div className="flex flex-wrap gap-2">
            {endBackChoices(calc.close_back_min).map((m) => <BigButton key={m} tone={m === back ? "primary" : "neutral"} onClick={() => setBack(m)}>{m === 0 ? "지금" : `${m}분 전`}</BigButton>)}
          </div>
          <label className="mt-2 flex items-center gap-2 text-xl"><input type="checkbox" className="h-7 w-7" checked={worked} onChange={(e) => setWorked(e.target.checked)} />휴게 중에도 작업함</label>
        </div>
      )}
      {calc && calc.persons.length > 0 && (
        <div className="mt-3 text-lg">사람별: {calc.persons.map((p) => `${p.worker_name} ${p.work_min}분(공수 ${p.labor_hr})`).join(" · ")}</div>
      )}
      <div className="mt-3 border-t pt-3 text-xl">
        <div>
          양품·불량:{" "}
          {init.pending?.kind === "good" ? <b>양품 {showQty(check.good_qty)} (기본값)</b>
            : init.pending?.kind === "bad" ? <b className="text-red-700">불량 1 · 불량코드 {init.pending.defect}</b>
              : output === "선입선출" ? <b>양품 {init.good || "0"} · 불량 {init.bad || "0"}{init.defect ? ` · 불량코드 ${init.defect}` : ""}</b>
                : <b>수량 없음(0)</b>}
        </div>
        {over && <div className="text-base font-semibold text-red-700">지시수량을 넘습니다.</div>}
        {(init.pending?.kind === "bad" || Number(init.bad || 0) > 0) && <div className="text-base font-semibold text-amber-800">{BAD_WARN}</div>}
        <label className="mt-2 flex items-center gap-2">
          <input type="checkbox" className="h-7 w-7" checked={procOn} disabled={forced || !canProcDone} onChange={(e) => setProcDone(e.target.checked)} />
          <span>공정완료{!canProcDone ? " — 공정완료는 반장·검사원이 합니다 — 관리자호출" : ""}</span>
        </label>
        {(procOn || !check.ok) && uniq.length > 0 && (
          <div className="mt-1">
            <div className="text-base font-semibold text-slate-600">{check.ok ? "공정완료 경고" : "공정완료를 켤 수 없는 사유"}</div>
            <ul className="list-disc pl-6 text-lg text-red-700">{uniq.map((t) => <li key={t}>{t}</li>)}</ul>
          </div>
        )}
        {check.warnings.length > 0 && <ul className="mt-1 list-disc pl-6 text-base text-amber-800">{check.warnings.map((t) => <li key={t}>{t}</li>)}</ul>}
        {check.panels.some((p) => p.messages.length > 0 && p.can_proc_done) && (
          <ul className="mt-1 list-disc pl-6 text-base text-amber-800">{check.panels.filter((p) => p.can_proc_done).flatMap((p) => p.messages).map((t) => <li key={t}>패널: {t}</li>)}</ul>
        )}
      </div>
      <div className="mt-3"><TextField label="비고" value={remark} onChange={setRemark} /></div>
    </Modal>
  );
}
