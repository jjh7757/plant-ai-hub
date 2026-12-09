// P03-07 자재투입 탭 (03 5.8·7.16절). 번호를 읽거나(스캐너·화면 키보드) 목록에서 골라 [투입]한다.
// 용접재료(04 불출), 출고 통지가 없는 자재, 정지 중 등은 서버가 막고 그 문구를 그대로 보인다.
import { useCallback, useEffect, useRef, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import { usePop } from "../context";
import { CertViewer } from "../mt/CertViewer";
import { HeatKeys, NumPad } from "../mt/NumPad";
import {
  addInput, cancelInput, errCode, errDetail, errMsg, getInputs, scanInput,
  type InputCandidate, type InputRow, type InputScan, type InputsResp,
} from "./ppApi";
import { hm, parseQty, qtyText } from "./logic";
import { reloadMain, useMainPoll, usePpMain } from "./ppStore";
import { ErrorLine, InfoLine, Td, TextField, Th, useConfirm, useForeman } from "./ui";

type Src = InputScan["src"];
interface QtyAsk { src: Src; label: string; remain: string | null; unit: string | null; confirmOther: boolean }

export function InputTab() {
  const { openDialog } = usePop();
  const m = usePpMain();
  const wo = m?.selected?.wo.wo_seq ?? null;
  const [data, setData] = useState<InputsResp | null>(null);
  const [target, setTarget] = useState<number | null>(null);
  const [view, setView] = useState<"cand" | "done">("cand");
  const [code, setCode] = useState("");
  const [keys, setKeys] = useState(false);
  const [qtyAsk, setQtyAsk] = useState<QtyAsk | null>(null);
  const [qty, setQty] = useState("");
  const [cert, setCert] = useState<number | null>(null);
  const [cancel, setCancel] = useState<{ row: InputRow; reason: string } | null>(null);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirm, confirmNode] = useConfirm();
  const [askForeman, foremanNode] = useForeman();
  const inputRef = useRef<HTMLInputElement>(null);
  // 실적이 시작·종료되면(메인이 다시 읽힌 뒤) 이 목록도 다시 읽는다
  const stamp = `${m?.selected?.result?.result_seq ?? ""}|${m?.selected?.result?.paused ?? ""}|${m?.tabs.inputs.count ?? ""}`;

  const mainPoll = useMainPoll();
  const load = useCallback(async (poll = false) => {
    if (wo === null) { setData(null); return; }
    try {
      const r = await getInputs(wo, poll);
      setData(r);
      setTarget((cur) => (cur !== null && r.targets.some((t) => t.result_seq === cur) ? cur : (r.open_result?.result_seq ?? r.targets.find((t) => t.default)?.result_seq ?? r.targets[0]?.result_seq ?? null)));
    } catch (e) { setErr(errMsg(e)); }
  }, [wo]);
  useEffect(() => { void load(mainPoll()); }, [load, stamp]);  // eslint-disable-line react-hooks/exhaustive-deps

  if (wo === null) return <div className="text-slate-400">생산품목을 고르세요.</div>;
  const paused = !!data?.open_result?.paused;

  const submit = async (src: Src, q: string | undefined, confirmOther: boolean) => {
    setBusy(true); setErr(""); setInfo("");
    try {
      let other = confirmOther;
      for (let i = 0; i < 2; i += 1) {
        try {
          const r = await addInput({ wo_seq: wo, result_seq: target ?? undefined, src, qty: q, confirm_other_wo: other || undefined });
          setInfo(`투입했습니다. ${r.input.input_kind_name} ${r.input.piece_no ?? r.input.tag_no ?? r.input.prod_lot_no ?? ""} ${r.input.qty} ${r.input.unit_cd ?? ""}`);
          setQtyAsk(null); setCode("");
          await load(); void reloadMain();
          return;
        } catch (e) {
          const d = errDetail(e);
          if (!other && d.confirmable === true && errCode(e) === "other_wo") {
            if (!(await confirm(`${errMsg(e)}\n다른 작업지시(${String(d.other_wo_no ?? "")})의 자재입니다. 그래도 투입합니까?`, "투입", "취소"))) return;
            other = true; continue;
          }
          throw e;
        }
      }
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const flow = (s: { kind: string; no: string; src: Src; confirmable?: boolean }, c?: InputCandidate) => {
    if (s.kind === "식별표") {
      setQty(""); setQtyAsk({ src: s.src, label: `식별표 ${s.no}`, remain: c?.remain_qty ?? null, unit: c?.unit_cd ?? null, confirmOther: !!s.confirmable });
    } else void submit(s.src, undefined, !!s.confirmable);
  };

  const read = async (raw: string) => {
    const v = raw.trim();
    if (!v) return;
    setBusy(true); setErr(""); setInfo("");
    try {
      const s = await scanInput(wo, v);
      if (!s.can_input && !s.confirmable) { setErr(s.block_message ?? "투입할 수 없는 자재입니다."); return; }
      const c = data?.candidates.find((x) => (s.src.tag_seq && x.tag_seq === s.src.tag_seq) || (s.src.piece_seq && x.piece_seq === s.src.piece_seq));
      setBusy(false);
      flow(s, c);
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const fromCand = (c: InputCandidate) => {
    const src: Src = c.kind === "식별표" ? { tag_seq: c.tag_seq ?? undefined } : c.kind === "피스" ? { piece_seq: c.piece_seq ?? undefined } : { prod_lot_seq: c.prod_lot_seq ?? undefined };
    flow({ kind: c.kind, no: c.tag_no ?? c.piece_no ?? c.prod_lot_no ?? "", src }, c);
  };

  const doCancel = async () => {
    if (!cancel) return;
    const { row, reason } = cancel;
    setCancel(null); setBusy(true); setErr(""); setInfo("");
    try {
      let token: string | undefined;
      for (let i = 0; i < 2; i += 1) {
        try { await cancelInput(row.input_seq, { reason: reason.trim(), confirm_token: token }); setInfo("투입을 취소했습니다."); await load(); void reloadMain(); return; }
        catch (e) {
          if (errCode(e) === "need_foreman" && !token) {
            const d = errDetail(e);
            const t = await askForeman(String(d.func_cd ?? "PP.EDIT.CREW"), String(d.ref ?? `input:${row.input_seq}`), "반장 확인 — 투입취소");
            if (!t) return;
            token = t; continue;
          }
          throw e;
        }
      }
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const qOk = (() => { const n = parseQty(qty); return n !== null && n > 0; })();

  return (
    <div className="space-y-2">
      {confirmNode}{foremanNode}
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-lg font-semibold">투입 대상 실적</span>
        {data && data.targets.length === 0 && <span className="text-amber-800">열린 작업이 없습니다. 작업을 시작하거나 오늘 종료한 실적이 있어야 합니다.</span>}
        {data?.targets.map((t) => (
          <BigButton key={t.result_seq} className="min-h-12" tone={t.result_seq === target ? "primary" : "neutral"} onClick={() => setTarget(t.result_seq)}>
            {t.result_no} {hm(t.start_at)}{t.end_at ? `~${hm(t.end_at)} 종료` : "~"}
          </BigButton>
        ))}
        {paused && <span className="rounded bg-amber-500 px-2 text-slate-900">정지 중 — 투입할 수 없습니다</span>}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <input
          ref={inputRef}
          value={code}
          onChange={(e) => setCode(e.target.value.toUpperCase())}
          onKeyDown={(e) => { if (e.key === "Enter") void read(code); }}
          placeholder="식별표·피스·생산 Lot 번호 (QR 읽기 또는 입력)"
          className="h-14 min-w-72 flex-1 rounded-lg border-2 border-slate-400 px-3 text-xl"
          style={{ userSelect: "text" }}
        />
        <BigButton onClick={() => setKeys(!keys)}>{keys ? "키보드 닫기" : "화면 키보드"}</BigButton>
        <BigButton tone="primary" disabled={busy || !code.trim()} onClick={() => void read(code)}>읽기</BigButton>
        <BigButton onClick={() => openDialog("P03-10", { input_mode: true })}>절단</BigButton>
      </div>
      {keys && <div className="flex justify-center"><HeatKeys onKey={(c) => setCode((v) => v + c)} onBack={() => setCode((v) => v.slice(0, -1))} onClear={() => setCode("")} /></div>}
      <ErrorLine msg={err} /><InfoLine msg={info} />

      <div className="flex gap-2">
        <BigButton className="min-h-12" tone={view === "cand" ? "primary" : "neutral"} onClick={() => setView("cand")}>투입할 수 있는 자재</BigButton>
        <BigButton className="min-h-12" tone={view === "done" ? "primary" : "neutral"} onClick={() => setView("done")}>이 작업지시의 투입 ({data?.inputs.length ?? 0})</BigButton>
      </div>

      {view === "cand" ? (
        <table className="w-full border-collapse">
          <thead><tr><Th>구분</Th><Th>출고</Th><Th>품명·규격</Th><Th>LotNo</Th><Th>용해번호</Th><Th>번호</Th><Th>상태</Th><Th>남은 수량</Th><Th></Th></tr></thead>
          <tbody>
            {(data?.candidates ?? []).length === 0 && <tr><Td className="text-slate-500">투입할 수 있는 자재가 없습니다.</Td></tr>}
            {(data?.candidates ?? []).map((c, i) => (
              <tr key={`${c.kind}-${c.tag_seq ?? c.piece_seq ?? c.prod_lot_seq ?? i}`} className={c.can_input ? "" : "text-slate-400"}>
                <Td>{c.kind}{c.is_remnant ? " (잔재)" : ""}</Td>
                <Td className="whitespace-nowrap">{c.out_date} {c.erp_out_no}-{c.erp_out_serl}</Td>
                <Td>{c.item_name} {c.spec}</Td><Td>{c.lot_no}</Td><Td>{c.heat_no}</Td>
                <Td>{c.tag_no ?? c.piece_no ?? c.prod_lot_no}{c.length_mm ? ` · ${c.length_mm}mm` : ""}</Td>
                <Td>{c.status_name}</Td><Td>{c.remain_qty} {c.unit_cd}</Td>
                <Td className="flex flex-wrap gap-2">
                  <BigButton className="min-h-12" tone="primary" disabled={!c.can_input || busy || paused} title={c.block_message ?? ""} onClick={() => fromCand(c)}>투입</BigButton>
                  {c.issue_seq ? <BigButton className="min-h-12" onClick={() => setCert(c.issue_seq)}>성적서 보기</BigButton> : null}
                  {!c.can_input && c.block_message && <span className="self-center text-sm text-amber-800">{c.block_message}</span>}
                </Td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <table className="w-full border-collapse">
          <thead><tr><Th>실적</Th><Th>구분</Th><Th>번호</Th><Th>품명</Th><Th>LotNo</Th><Th>용해번호</Th><Th>수량</Th><Th>투입한 사람</Th><Th>시각</Th><Th>상태</Th><Th>송신</Th><Th></Th></tr></thead>
          <tbody>
            {(data?.inputs ?? []).length === 0 && <tr><Td className="text-slate-500">투입 기록이 없습니다.</Td></tr>}
            {(data?.inputs ?? []).map((r) => (
              <tr key={r.input_seq} className={r.status_name === "취소" ? "text-slate-400 line-through" : ""}>
                <Td>{r.result_no}</Td><Td>{r.input_kind_name}</Td><Td>{r.piece_no ?? r.tag_no ?? r.prod_lot_no}</Td><Td>{r.item_name}</Td><Td>{r.lot_no}</Td><Td>{r.heat_no}</Td>
                <Td>{r.qty} {r.unit_cd}</Td><Td>{r.input_by_name}</Td><Td>{hm(r.input_at)}</Td><Td>{r.status_name}{r.other_wo ? " (다른 작업지시)" : ""}</Td><Td>{r.send_state_name ?? ""}</Td>
                <Td>{r.status_name !== "취소" && <BigButton className="min-h-12" onClick={() => setCancel({ row: r, reason: "" })}>투입취소</BigButton>}</Td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {qtyAsk && (
        <Modal title="식별표 투입" footer={<><BigButton onClick={() => setQtyAsk(null)}>취소</BigButton><BigButton tone="primary" disabled={!qOk || busy} onClick={() => void submit(qtyAsk.src, qtyText(qty), qtyAsk.confirmOther)}>투입</BigButton></>}>
          <div className="mb-2 text-lg">{qtyAsk.label}{qtyAsk.remain ? ` · 남은 수량 ${qtyAsk.remain} ${qtyAsk.unit ?? ""}` : ""}</div>
          <ErrorLine msg={err} />
          <div className="mb-3 flex h-16 items-center justify-center rounded-lg border-2 border-slate-400 text-3xl">{qty || "0"} {qtyAsk.unit ?? ""}</div>
          <div className="flex justify-center"><NumPad value={qty} onChange={setQty} /></div>
        </Modal>
      )}
      {cert !== null && <Modal title="성적서 보기" wide onClose={() => setCert(null)}><CertViewer issueSeq={cert} /></Modal>}
      {cancel && (
        <Modal title="투입취소" footer={<><BigButton onClick={() => setCancel(null)}>닫기</BigButton><BigButton tone="danger" disabled={!cancel.reason.trim()} onClick={() => void doCancel()}>투입취소</BigButton></>}>
          <div className="mb-2">{cancel.row.piece_no ?? cancel.row.tag_no ?? cancel.row.prod_lot_no} {cancel.row.qty} {cancel.row.unit_cd}</div>
          <TextField label="취소 사유 (필수)" value={cancel.reason} onChange={(v) => setCancel({ ...cancel, reason: v })} />
        </Modal>
      )}
    </div>
  );
}
