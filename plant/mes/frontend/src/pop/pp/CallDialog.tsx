// P03-05 관리자호출 (03 5.6·7.11절). 호출 창, 내 단말의 열린 호출, (호출을 받는 사람이면) 응답 목록.
// ctx(선택): { call_kind_name: "품질", wo_seq } — 정지 창의 [관리자호출 품질]이 넘긴다.
import { useCallback, useEffect, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import { usePop } from "../context";
import type { PopDialogProps } from "../panels";
import { cancelCall, createCall, doneCall, errMsg, getCalls, receiveCall, type CallRow, type CallsResp } from "./ppApi";
import { hm, minText } from "./logic";
import { reloadMain, usePpMain } from "./ppStore";
import { ErrorLine, InfoLine, Td, TextField, Th } from "./ui";

export function CallDialog({ ctx, onClose }: PopDialogProps) {
  const { openDialog } = usePop();
  const m = usePpMain();
  const selWo = m?.selected?.wo;
  const [data, setData] = useState<CallsResp | null>(null);
  const [kind, setKind] = useState("");
  const [reason, setReason] = useState("");
  const [memo, setMemo] = useState("");
  const [withWo, setWithWo] = useState(true);
  const [note, setNote] = useState<{ call: CallRow; text: string } | null>(null);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try { setData(await getCalls()); } catch (e) { setErr(errMsg(e)); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  // 정지 창이 넘긴 호출구분 이름으로 처음 고른다
  useEffect(() => {
    const want = ctx?.call_kind_name as string | undefined;
    if (want && data && !kind) { const k = data.kinds.find((x) => x.name === want); if (k) setKind(k.code); }
  }, [ctx, data, kind]);

  const woSeq = withWo ? (selWo?.wo_seq ?? (ctx?.wo_seq as number | undefined) ?? null) : null;
  const reasons = (data?.reasons ?? []).filter((r) => r.call_kind === kind);

  const after = async (msg?: string) => { if (msg) setInfo(msg); await load(); void reloadMain(); };
  const run = async (fn: () => Promise<unknown>, msg?: string) => {
    setBusy(true); setErr(""); setInfo("");
    try { await fn(); await after(msg); } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const call = () => run(async () => {
    const r = await createCall({ call_kind: kind, call_reason: reason, memo: memo.trim() || undefined, wo_seq: woSeq });
    setInfo(r.existing ? "이미 같은 구분의 호출이 열려 있습니다. 그 호출을 보입니다." : "호출했습니다.");
    setReason(""); setMemo("");
  });

  const callRow = (c: CallRow, answer: boolean) => (
    <tr key={c.call_seq}>
      <Td>{hm(c.called_at)}</Td>
      {answer && <Td>{c.crew_cd ?? ""} {c.term_no ?? ""}</Td>}
      <Td>{c.call_kind_name}</Td><Td>{c.call_reason_name}{c.memo ? ` (${c.memo})` : ""}</Td>
      {answer && <Td>{c.called_by_name ?? ""}</Td>}
      <Td>{c.erp_wo_no ?? ""}</Td>
      <Td className="font-semibold">{c.status_name}{c.recv_name ? ` · ${c.recv_name}` : ""}</Td>
      <Td>{minText(c.elapsed_min)}</Td>
      <Td className="flex flex-wrap gap-2">
        {!answer && <BigButton className="min-h-12" disabled={busy} onClick={() => void run(() => cancelCall(c.call_seq), "호출을 취소했습니다.")}>취소</BigButton>}
        {answer && c.status_name === "호출" && <BigButton className="min-h-12" disabled={busy} onClick={() => void run(() => receiveCall(c.call_seq), "접수했습니다.")}>접수</BigButton>}
        {answer && (c.status_name === "호출" || c.status_name === "접수") && <BigButton className="min-h-12" tone="primary" disabled={busy} onClick={() => setNote({ call: c, text: "" })}>조치완료</BigButton>}
        {answer && c.call_kind_name === "품질" && (
          <BigButton className="min-h-12" onClick={() => openDialog("P05-02", { call_seq: c.call_seq, wo_seq: c.wo_seq, memo: c.call_reason_name })}>검사 요청</BigButton>
        )}
      </Td>
    </tr>
  );

  return (
    <Modal title="관리자호출" wide onClose={onClose}>
      <ErrorLine msg={err} /><InfoLine msg={info} />
      <section className="mb-5 space-y-3">
        <div>
          <div className="mb-1 text-base font-semibold text-slate-600">호출구분 (필수)</div>
          <div className="flex flex-wrap gap-2">
            {(data?.kinds ?? []).map((k) => <BigButton key={k.code} tone={k.code === kind ? "primary" : "neutral"} onClick={() => { setKind(k.code); setReason(""); }}>{k.name}</BigButton>)}
          </div>
        </div>
        {kind && (
          <div>
            <div className="mb-1 text-base font-semibold text-slate-600">호출 사유 (필수)</div>
            <div className="flex flex-wrap gap-2">
              {reasons.map((r) => <BigButton key={r.code} tone={r.code === reason ? "primary" : "neutral"} onClick={() => setReason(r.code)}>{r.name}</BigButton>)}
            </div>
          </div>
        )}
        <TextField label="메모" value={memo} onChange={setMemo} />
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-lg">작업지시 <b>{woSeq && selWo ? selWo.erp_wo_no : "없음"}</b></span>
          {selWo && <BigButton onClick={() => setWithWo(!withWo)}>{withWo ? "작업지시 없음으로" : "고른 작업지시로"}</BigButton>}
          <BigButton tone="danger" className="ml-auto" disabled={busy || !kind || !reason} onClick={() => void call()}>호출</BigButton>
        </div>
      </section>

      <section className="mb-5">
        <div className="mb-1 text-lg font-bold">이 단말의 열린 호출</div>
        {(data?.mine ?? []).length === 0 ? <div className="text-slate-500">열린 호출이 없습니다.</div> : (
          <table className="w-full border-collapse">
            <thead><tr><Th>호출</Th><Th>구분</Th><Th>사유</Th><Th>작업지시</Th><Th>상태</Th><Th>경과</Th><Th></Th></tr></thead>
            <tbody>{(data?.mine ?? []).map((c) => callRow(c, false))}</tbody>
          </table>
        )}
      </section>

      {(data?.answer ?? []).length > 0 && (
        <section>
          <div className="mb-1 text-lg font-bold">응답할 호출</div>
          <table className="w-full border-collapse">
            <thead><tr><Th>호출</Th><Th>작업반·단말</Th><Th>구분</Th><Th>사유</Th><Th>호출한 사람</Th><Th>작업지시</Th><Th>상태</Th><Th>경과</Th><Th></Th></tr></thead>
            <tbody>{(data?.answer ?? []).map((c) => callRow(c, true))}</tbody>
          </table>
        </section>
      )}

      {note && (
        <Modal
          title="조치완료"
          footer={<><BigButton onClick={() => setNote(null)}>취소</BigButton><BigButton tone="primary" disabled={!note.text.trim()} onClick={() => { const n = note; setNote(null); void run(() => doneCall(n.call.call_seq, n.text.trim()), "조치완료로 남겼습니다."); }}>저장</BigButton></>}
        >
          <TextField label="조치 내용 (필수)" value={note.text} onChange={(v) => setNote({ ...note, text: v })} />
        </Modal>
      )}
    </Modal>
  );
}
