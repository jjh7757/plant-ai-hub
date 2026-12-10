// P03-10 절단 패널 PP_CUT (03 5.11·7.15절) — ⑥ 작업조건 자리(공정 P10). P03-07의 [절단]은 같은 부품을 창(투입 모드)으로 연다.
// 원재(식별표·피스)를 읽고, 피스 시트를 채우고, 계산을 미리 보고, 저장한다. 저장하면 서버가 피스를 채번한다.
// 이기 확인은 자른 사람과 다른 사람이 한다(서버가 판정, 필요하면 사번 + PIN 확인 창). 라벨 출력 주소는 POP에 아직 없어 [라벨 재출력]은 두지 않았다.
import { useCallback, useEffect, useMemo, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import type { PopDialogProps, PopPanelProps } from "../panels";
import { HeatKeys } from "../mt/NumPad";
import { printBlob, printPieceLabel, scanCode, type ScanResult } from "../mt/mtApi";
import {
  cancelCut, errCode, errDetail, errMsg, getCuts, previewCut, saveCut, verifyPiece,
  type CutBody, type CutPreview, type CutsResp,
} from "./ppApi";
import { useTransferMethods } from "./codesStore";
import { cutCanSave, emptyPiece, hm, isLengthUnit, parseQty, pieceBody, progressText, qtyText, type CutPieceDraft } from "./logic";
import { reloadMain, useMainPoll, usePpMain } from "./ppStore";
import { ErrorLine, InfoLine, NumField, TextField, useForeman } from "./ui";

export function CutPanel({ ctx, wo: woProp, result: resProp, state, inputMode = false }: PopPanelProps & { inputMode?: boolean }) {
  const woCtx = (woProp ?? ctx.wo) as { wo_seq?: number } | undefined;
  const wo = Number(woCtx?.wo_seq ?? ctx.wo_seq ?? 0) || null;
  const [data, setData] = useState<CutsResp | null>(null);
  const [src, setSrc] = useState<ScanResult | null>(null);
  const [code, setCode] = useState("");
  const [keys, setKeys] = useState(false);
  const [stockLen, setStockLen] = useState("");
  const [useQty, setUseQty] = useState("");
  const [kerf, setKerf] = useState("");
  const [pieces, setPieces] = useState<CutPieceDraft[]>([emptyPiece("", inputMode)]);
  const [preview, setPreview] = useState<CutPreview | null>(null);
  const [cancel, setCancel] = useState<{ cut_seq: number; reason: string } | null>(null);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);
  const [askForeman, foremanNode] = useForeman();
  const transferMethods = useTransferMethods();
  const m = usePpMain();
  const stamp = `${(resProp ?? (ctx.result as { result_seq?: number } | null))?.result_seq ?? ""}|${m?.selected?.panels.length ?? ""}`;

  const mainPoll = useMainPoll();
  const load = useCallback(async (poll = false) => {
    if (wo === null) return;
    try { const r = await getCuts(wo, poll); setData(r); setKerf((k) => k || String(r.kerf_mm_default)); } catch (e) { setErr(errMsg(e)); }
  }, [wo]);
  useEffect(() => { void load(mainPoll()); }, [load, stamp]);  // eslint-disable-line react-hooks/exhaustive-deps

  const detail = src?.detail ?? {};
  const unit = String(detail.unit_cd ?? "");
  const byLength = src ? src.kind === "피스" || isLengthUnit(unit) : true;
  const codes = ((state?.block_codes as string[] | undefined) ?? []);
  const hasOpen = state ? !codes.includes("PP_NO_OPEN") : !!data?.open_result;
  const paused = state ? !!state.frame_block && state.frame_block === "PP_PAUSED" : !!data?.open_result?.paused;
  const canSave = cutCanSave((state as never) ?? null, hasOpen, paused);

  /** 요청 본문. 틀린 칸이 있으면 안내 */
  const built = useMemo((): { body: CutBody | null; message: string | null } => {
    if (!wo || !src) return { body: null, message: "원재를 읽으십시오." };
    if (src.kind === "생산Lot") return { body: null, message: "생산 Lot은 자를 수 없습니다." };
    const out = [];
    for (const p of pieces) {
      const r = pieceBody(p, byLength);
      if (!r.body) return { body: null, message: r.message };
      out.push(r.body);
    }
    const body: CutBody = { wo_seq: wo, src: src.kind === "식별표" ? { tag_seq: src.seq } : { piece_seq: src.seq }, pieces: out };
    if (byLength && stockLen.trim() && src.kind === "식별표") { const n = parseQty(stockLen); if (n !== null && n > 0) body.stock_length_mm = n; }
    if (!byLength && useQty.trim()) { const n = parseQty(useQty); if (n !== null && n > 0) body.use_qty = qtyText(useQty); }
    const k = parseQty(kerf);
    if (k !== null && kerf.trim()) body.kerf_mm = k;
    return { body, message: null };
  }, [wo, src, pieces, byLength, stockLen, useQty, kerf]);

  // 계산 미리 보기(저장하지 않는다)
  useEffect(() => {
    setPreview(null);
    if (!built.body) return;
    let alive = true;
    const t = setTimeout(() => {
      previewCut(built.body as CutBody).then((r) => { if (alive) { setPreview(r); setErr((e) => (e.startsWith("계산:") ? "" : e)); } })
        .catch((e) => { if (alive) setErr(`계산: ${errMsg(e)}`); });
    }, 400);
    return () => { alive = false; clearTimeout(t); };
  }, [built.body]);

  const read = async (raw: string) => {
    const v = raw.trim();
    if (!v) return;
    setBusy(true); setErr(""); setInfo("");
    try {
      const r = await scanCode(v);
      if (r.kind === "생산Lot") { setErr("생산 Lot은 자를 수 없습니다. 식별표나 피스를 읽으십시오."); return; }
      setSrc(r); setCode("");
      setPieces((ps) => ps.map((p) => ({ ...p, inputNow: inputMode })));
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const save = async () => {
    if (!built.body) { setErr(built.message ?? ""); return; }
    const body: CutBody = { ...built.body };
    if (preview?.remnant) body.remnant = { transfer_method: pieces[0]?.method };
    setBusy(true); setErr(""); setInfo("");
    try {
      const r = await saveCut(body);
      const bad = r.inputs.filter((i) => i.message).map((i) => `${i.piece_no}: ${i.message}`);
      setInfo(`절단을 저장했습니다. 피스 ${r.pieces.map((p) => p.piece_no).join(", ")}${r.remnant_length_mm ? ` · 잔재 ${r.remnant_length_mm}mm` : ""}.${bad.length ? ` 바로 투입 안 됨: ${bad.join(" / ")}` : ""}`);
      setSrc(null); setPieces([emptyPiece("", inputMode)]); setStockLen(""); setUseQty(""); setPreview(null);
      await load(); void reloadMain();
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const reprint = async (pieceSeq: number, pieceNo: string) => {
    setBusy(true); setErr(""); setInfo("");
    try { const r = await printPieceLabel(pieceSeq); printBlob(r.blob); setInfo(`${pieceNo} 라벨을 출력했습니다. (${r.count}번째)`); }
    catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const verify = async (pieceSeq: number) => {
    setBusy(true); setErr(""); setInfo("");
    try {
      let token: string | undefined;
      for (let i = 0; i < 2; i += 1) {
        try { const r = await verifyPiece(pieceSeq, { confirm_token: token }); setInfo(`${r.piece_no} 이기를 확인했습니다. (${r.status_name})`); await load(); return; }
        catch (e) {
          if (errCode(e) === "need_foreman" && !token) {
            const d = errDetail(e);
            const t = await askForeman(String(d.func_cd ?? "MT.TRANSFER.VERIFY"), String(d.ref ?? `piece:${pieceSeq}`), "이기 확인 — 확인하는 사람의 사번 + PIN");
            if (!t) return;
            token = t; continue;
          }
          throw e;
        }
      }
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const doCancel = async () => {
    if (!cancel) return;
    const c = cancel;
    setCancel(null); setBusy(true); setErr(""); setInfo("");
    try {
      let token: string | undefined;
      for (let i = 0; i < 2; i += 1) {
        try { await cancelCut(c.cut_seq, { reason: c.reason.trim(), confirm_token: token }); setInfo("절단을 취소했습니다."); await load(); void reloadMain(); return; }
        catch (e) {
          if (errCode(e) === "need_foreman" && !token) {
            const d = errDetail(e);
            const t = await askForeman(String(d.func_cd ?? "PP.EDIT.CREW"), String(d.ref ?? `cut:${c.cut_seq}`), "반장 확인 — 절단 취소");
            if (!t) return;
            token = t; continue;
          }
          throw e;
        }
      }
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const upd = (i: number, patch: Partial<CutPieceDraft>) => setPieces((ps) => ps.map((p, j) => (j === i ? { ...p, ...patch } : p)));

  if (wo === null) return <div className="text-slate-400">생산품목을 고르세요.</div>;
  const progress = state?.progress as { done: number; total: number | null; label: string } | null | undefined;

  return (
    <div className="space-y-3 text-lg">
      {foremanNode}
      <div className="flex flex-wrap items-center gap-3">
        <span className="font-bold">절단</span>
        {progress && <span className="text-sky-800">{progressText(progress)}</span>}
        {!canSave && <span className="rounded bg-amber-100 px-2 text-base text-amber-800">{hasOpen ? (paused ? "작업 정지 중에는 저장할 수 없습니다." : "저장할 수 없습니다.") : "작업 시작 먼저 하십시오."}</span>}
      </div>
      <ErrorLine msg={err} /><InfoLine msg={info} />

      <section className="space-y-2 rounded border border-slate-300 p-2">
        <div className="font-semibold">원재</div>
        <div className="flex flex-wrap items-center gap-2">
          <input
            value={code}
            onChange={(e) => setCode(e.target.value.toUpperCase())}
            onKeyDown={(e) => { if (e.key === "Enter") void read(code); }}
            placeholder="식별표·피스 번호 (QR 읽기)"
            className="h-14 min-w-60 flex-1 rounded-lg border-2 border-slate-400 px-3 text-xl"
            style={{ userSelect: "text" }}
          />
          <BigButton onClick={() => setKeys(!keys)}>{keys ? "키보드 닫기" : "화면 키보드"}</BigButton>
          <BigButton tone="primary" disabled={busy || !code.trim()} onClick={() => void read(code)}>읽기</BigButton>
        </div>
        {keys && <div className="flex justify-center"><HeatKeys onKey={(c) => setCode((v) => v + c)} onBack={() => setCode((v) => v.slice(0, -1))} onClear={() => setCode("")} /></div>}
        {src && (
          <div className="text-base">
            <b>{src.kind} {src.no}</b> · {String(detail.item_name ?? "")} · LotNo {String(detail.lot_no ?? "")} · 용해번호 {String(detail.heat_no ?? "")} · {String(detail.status_name ?? "")}
            {detail.remain_qty !== undefined ? ` · 남은 ${String(detail.remain_qty)} ${unit}` : ""}{detail.length_mm ? ` · 길이 ${String(detail.length_mm)}mm` : ""}
          </div>
        )}
        {src && (
          <div className="flex flex-wrap items-center gap-3">
            {byLength && src.kind === "식별표" && <NumField label="원재 길이(mm, 비우면 규격의 길이)" value={stockLen} onChange={setStockLen} />}
            {!byLength && <NumField label="사용 수량" value={useQty} onChange={setUseQty} />}
            <NumField label="절단 여유(mm)" value={kerf} onChange={setKerf} />
          </div>
        )}
      </section>

      <section className="space-y-2 rounded border border-slate-300 p-2">
        <div className="flex items-center gap-3 font-semibold">피스<BigButton className="min-h-12" onClick={() => setPieces([...pieces, emptyPiece(pieces[0]?.method ?? "", inputMode)])}>피스 추가</BigButton></div>
        {pieces.map((p, i) => (
          <div key={i} className="flex flex-wrap items-end gap-2 border-b border-slate-200 pb-2">
            <span className="w-8 text-xl font-bold">{i + 1}</span>
            {byLength ? <NumField label="길이(mm)" value={p.length} onChange={(v) => upd(i, { length: v })} /> : <NumField label="수량" value={p.qty} onChange={(v) => upd(i, { qty: v })} />}
            <select className="h-14 rounded-lg border-2 border-slate-400 bg-white px-2 text-xl" value={p.method} onChange={(e) => upd(i, { method: e.target.value })}>
              <option value="">이기방법</option>
              {transferMethods.map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
            <TextField className="w-48" placeholder="이기 표시(비우면 용해번호 피스번호)" value={p.mark} onChange={(v) => upd(i, { mark: v })} />
            <TextField className="w-32" placeholder="보관 위치" value={p.location} onChange={(v) => upd(i, { location: v })} />
            {!byLength && <TextField className="w-36" placeholder="치수" value={p.dims} onChange={(v) => upd(i, { dims: v })} />}
            {inputMode && <label className="flex h-14 items-center gap-2"><input type="checkbox" className="h-7 w-7" checked={p.inputNow} onChange={(e) => upd(i, { inputNow: e.target.checked })} />바로 투입</label>}
            <BigButton className="min-h-12" disabled={pieces.length <= 1} onClick={() => setPieces(pieces.filter((_, j) => j !== i))}>빼기</BigButton>
          </div>
        ))}
        {preview && (
          <div className="text-base">
            계산: 사용 {preview.consumed_qty} {unit} · 절단 여유 {preview.kerf_mm ?? "—"}mm · 손실 {preview.loss_qty}
            {preview.remnant ? ` · 잔재 ${preview.remnant.length_mm}mm` : " · 잔재 없음"} · 원재 남은 {preview.remain_qty}
          </div>
        )}
        {!built.body && built.message && src && <div className="text-base text-slate-500">{built.message}</div>}
        <BigButton tone="primary" disabled={busy || !canSave || !built.body} onClick={() => void save()}>저장</BigButton>
      </section>

      <section>
        <div className="mb-1 font-semibold">이 작업의 절단 기록</div>
        {(data?.cuts ?? []).length === 0 && <div className="text-slate-500">절단 기록이 없습니다.</div>}
        {(data?.cuts ?? []).map((c) => (
          <div key={c.cut_seq} className={`mb-2 rounded border p-2 ${c.canceled ? "border-slate-200 text-slate-400 line-through" : "border-slate-300"}`}>
            <div className="flex flex-wrap items-center gap-3 text-base">
              <span>{hm(c.cut_at)} · {c.tag_no ?? c.src_piece_no} · 사용 {c.consumed_qty} · 손실 {c.loss_qty} · {c.cut_by ?? ""}</span>
              {!c.canceled && <BigButton className="min-h-12" disabled={busy} onClick={() => setCancel({ cut_seq: c.cut_seq, reason: "" })}>취소</BigButton>}
            </div>
            <div className="mt-1 flex flex-wrap gap-2">
              {c.pieces.map((p) => (
                <span key={p.piece_seq} className="flex items-center gap-2 rounded bg-slate-100 px-2 py-1 text-base">
                  {p.piece_no} {p.length_mm ? `${p.length_mm}mm` : p.qty}{p.is_remnant ? " (잔재)" : ""} · {p.status_name}
                  {p.status_name === "이기대기" && !c.canceled && <BigButton className="min-h-10 px-3 text-base" disabled={busy} onClick={() => void verify(p.piece_seq)}>이기 확인</BigButton>}
                  {!c.canceled && <BigButton className="min-h-10 px-3 text-base" disabled={busy} onClick={() => void reprint(p.piece_seq, p.piece_no)}>라벨 재출력</BigButton>}
                </span>
              ))}
            </div>
          </div>
        ))}
      </section>

      {cancel && (
        <Modal title="절단 취소" footer={<><BigButton onClick={() => setCancel(null)}>닫기</BigButton><BigButton tone="danger" disabled={!cancel.reason.trim()} onClick={() => void doCancel()}>절단 취소</BigButton></>}>
          <div className="mb-2 text-base text-slate-600">이기 확인 전이고 자른 사람일 때만 취소됩니다(아니면 반장 확인).</div>
          <TextField label="취소 사유 (필수)" value={cancel.reason} onChange={(v) => setCancel({ ...cancel, reason: v })} />
        </Modal>
      )}
    </div>
  );
}

/** P03-07의 [절단] — 투입 모드: 절단한 피스를 바로 투입할 수 있다 */
export function CutDialog({ onClose }: PopDialogProps) {
  const m = usePpMain();
  const sel = m?.selected;
  return (
    <Modal title="절단 (투입 모드)" wide onClose={onClose}>
      {sel ? (
        <CutPanel
          ctx={{ plant_seq: 0, crew_seq: 0, term_seq: 0, worker_seq: 0, wo: sel.wo, result: sel.result }}
          wo={sel.wo as unknown as PopPanelProps["wo"]}
          result={sel.result as unknown as PopPanelProps["result"]}
          inputMode
        />
      ) : "먼저 생산품목을 고르세요."}
    </Modal>
  );
}
