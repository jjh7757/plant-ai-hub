// P04-07 PWHT 패널 HT_PWHT (04 5.7절) — ⑥ 작업조건 자리(공정 P60).
//  머리 줄 · 장비(계측기 교정) · 목표 조건 · 장입 목록 · [장입] [가열 시작] [출로] [차트 첨부] · 진척.
// 장입·가열 시작·출로는 그 작업지시의 열린 실적에 묶인다(서버가 막는다). 이 화면은 사유를 그대로 보인다.
// 차지가 없으면 안내 문구만 보인다(차지는 04-14에서 만든다).
import { useCallback, useEffect, useRef, useState } from "react";
import { BigButton } from "../BigButton";
import { TextKeys } from "../Keypad";
import { Modal } from "../Modal";
import { usePop } from "../context";
import type { PopPanelProps } from "../panels";
import { NumPad } from "../wd/NumPad";
import { errMsg, getPanel, postAttach, postHeat, postLoad, postUnload, type HtGauge, type HtItem, type HtState } from "./htApi";

type Mode = null | { kind: "load" | "unload"; item: HtItem };
const hm = (iso: string | null) => (iso ? `${iso.slice(5, 10)} ${iso.slice(11, 16)}` : "—");
const gaugeText = (g: HtGauge) => (g.valid === null ? "확인 전" : g.valid ? `유효${g.due_date ? ` ~${g.due_date}` : ""}` : g.message || "교정 만료");

export function PwhtPanel({ ctx, onChanged }: PopPanelProps) {
  const { worker } = usePop();
  const canLoad = worker.funcs.includes("HT.LOAD");
  const wo = Number((ctx.wo as { wo_seq?: number } | undefined)?.wo_seq ?? ctx.wo_seq ?? 0) || null;
  const woNo = (ctx.wo as { erp_wo_no?: string } | undefined)?.erp_wo_no ?? "";
  const [st, setSt] = useState<HtState | null>(null);
  const [pick, setPick] = useState<number | undefined>();
  const [mode, setMode] = useState<Mode>(null);
  const [pos, setPos] = useState("");
  const [temp, setTemp] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);

  const reload = useCallback(async () => {
    if (!wo) return;
    try { setSt(await getPanel(wo, pick)); } catch (e) { setErr(errMsg(e, "PWHT 정보를 받지 못했습니다.")); }
  }, [wo, pick]);
  useEffect(() => { void reload(); }, [reload]);

  const run = async (fn: () => Promise<{ message: string }>) => {
    setBusy(true); setErr(""); setMsg("");
    try { setMsg((await fn()).message); setMode(null); await reload(); onChanged?.(); }
    catch (e) { setErr(errMsg(e)); }
    finally { setBusy(false); }
  };

  const onFile = async (f: File | undefined) => {
    if (!f || !st?.charge) return;
    const buf = new Uint8Array(await f.arrayBuffer());
    let bin = ""; buf.forEach((b) => { bin += String.fromCharCode(b); });
    await run(() => postAttach(st.charge!.charge_seq, [{ name: f.name, data_b64: btoa(bin) }]));
  };

  if (!wo) return <div className="text-slate-400">작업지시를 고르세요.</div>;
  if (!st) return <div className="text-slate-400">{err || "불러오는 중…"}</div>;
  const c = st.charge;
  if (!c) {
    return (
      <div className="space-y-2">
        <div className="text-lg text-slate-700">{st.messages[0] ?? "이 작업지시가 실린 차지가 없습니다 — 용접관리에 차지 계획을 요청하세요"}</div>
        <div className="text-base text-slate-500">[관리자호출]로 용접관리를 부를 수 있습니다.</div>
      </div>
    );
  }
  const mine = c.items.filter((i) => i.wo_seq === wo);
  const gaugeBad = st.block_codes.includes("HT_GAUGE_INVALID");
  const allLoaded = c.items.every((i) => i.loaded_at);
  const loadedAll = c.items.filter((i) => i.loaded_at).length;
  const tgt = `${c.tgt_temp_min_c}~${c.tgt_temp_max_c}°C · 유지 ≥ ${c.tgt_hold_min}분`
    + (c.tgt_heat_rate_max ? ` · ${c.tgt_rate_from_c ?? ""}°C 이상 승온 ≤ ${c.tgt_heat_rate_max}°C/h` : "")
    + (c.tgt_cool_rate_max ? ` · 냉각 ≤ ${c.tgt_cool_rate_max}°C/h` : "") + (c.tgt_load_max_c ? ` · 장입·출로 ≤ ${c.tgt_load_max_c}°C` : "");
  const nextLoad = mine.find((i) => !i.loaded_at);
  const nextUnload = mine.find((i) => i.loaded_at && !i.unloaded_at);
  const open = (kind: "load" | "unload", item: HtItem) => { setMode({ kind, item }); setPos(item.position || ""); setTemp(""); setErr(""); };

  return (
    <div className="space-y-2 text-base">
      <div className="flex flex-wrap items-center gap-3 text-lg font-semibold">
        <span>작업지시 {woNo}</span>
        {st.charges.length > 1 ? (
          <select className="rounded border px-2 py-1" value={c.charge_seq} onChange={(e) => setPick(Number(e.target.value))}>
            {st.charges.map((x) => <option key={x.charge_seq} value={x.charge_seq}>{x.charge_no} {x.status_name}</option>)}
          </select>
        ) : <span>차지 {c.charge_no}</span>}
        <span className="rounded bg-sky-100 px-2">상태 {c.status_name}</span><span>{c.ht_kind_name}</span><span>열전대 {c.tc_actual}</span>
      </div>
      <div className={gaugeBad ? "font-semibold text-red-700" : ""}>
        노 {c.furnace.gauge_no} ({gaugeText(c.furnace)}) · 기록계 {c.recorder.gauge_no} ({gaugeText(c.recorder)})
      </div>
      <div>목표: {tgt}</div>
      <table className="w-full text-left">
        <thead><tr className="text-slate-500"><th>순번</th><th>품목</th><th>작업지시</th><th>위치</th><th>장입</th><th>출로</th></tr></thead>
        <tbody>
          {c.items.map((i) => (
            <tr key={i.ci_seq} className={i.wo_seq === wo ? "bg-amber-50 font-semibold" : ""}>
              <td>{i.line_no}</td><td>{i.item_name}{i.joint_no ? ` (${i.joint_no})` : ""}</td><td>{i.erp_wo_no}</td><td>{i.position || "—"}</td>
              <td className={i.load_over ? "text-red-700" : ""}>{hm(i.loaded_at)}{i.load_temp_c !== null ? ` ${i.load_temp_c}°C` : ""}{i.loaded_by_nm ? ` ${i.loaded_by_nm}` : ""}</td>
              <td className={i.unload_over ? "text-red-700" : ""}>{hm(i.unloaded_at)}{i.unload_temp_c !== null ? ` ${i.unload_temp_c}°C` : ""}{i.unloaded_by_nm ? ` ${i.unloaded_by_nm}` : ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="flex flex-wrap items-center gap-2">
        <BigButton tone="primary" disabled={busy || !canLoad || !nextLoad || !st.can_save || gaugeBad} onClick={() => nextLoad && open("load", nextLoad)}>장입</BigButton>
        <BigButton tone="primary" disabled={busy || !canLoad || c.status_name !== "장입" || !allLoaded} onClick={() => void run(() => postHeat(c.charge_seq, wo))}>가열 시작</BigButton>
        <BigButton tone="primary" disabled={busy || !canLoad || !nextUnload || !["장입", "가열", "출로"].includes(c.status_name)} onClick={() => nextUnload && open("unload", nextUnload)}>출로</BigButton>
        <BigButton disabled={busy || !canLoad || !st.can_save && c.status_name !== "판정대기"} onClick={() => file.current?.click()}>차트 첨부</BigButton>
        <input ref={file} type="file" accept="image/*,application/pdf" capture="environment" className="hidden" onChange={(e) => { void onFile(e.target.files?.[0]); e.target.value = ""; }} />
        <span className="ml-2 text-lg">진척: 장입 {loadedAll}/{c.items.length} · 출로 {st.progress.done}/{st.progress.total}</span>
      </div>
      {st.messages.map((m) => <div key={m} className="text-red-700">{m}</div>)}
      {!st.can_proc_done && st.proc_done_message && <div className="text-amber-700">공정완료 막힘: {st.proc_done_message}</div>}
      {msg && <div className="text-emerald-700">{msg}</div>}
      {err && <div className="text-red-700">{err}</div>}

      {mode && (
        <Modal title={mode.kind === "load" ? `장입 — ${mode.item.line_no}번 ${mode.item.item_name ?? ""}` : `출로 — ${mode.item.line_no}번 ${mode.item.item_name ?? ""}`}
          onClose={() => setMode(null)}
          footer={<>
            <BigButton onClick={() => setMode(null)}>닫기</BigButton>
            <BigButton tone="primary" disabled={busy || !temp || (mode.kind === "load" && !pos.trim())}
              onClick={() => void run(() => mode.kind === "load"
                ? postLoad(c.charge_seq, mode.item.ci_seq, { position: pos.trim(), load_temp_c: temp })
                : postUnload(c.charge_seq, mode.item.ci_seq, { unload_temp_c: temp }))}>저장</BigButton>
          </>}>
          <div className="space-y-3">
            {mode.kind === "load" && (
              <div>
                <div>노 안 위치★: <b>{pos || "—"}</b></div>
                <TextKeys value={pos} onChange={setPos} maxLength={50} />
              </div>
            )}
            <div>{mode.kind === "load" ? "장입 온도(노 온도, °C)★" : "출로 온도(노 온도, °C)★"}: <b className="text-2xl">{temp || "—"}</b></div>
            <NumPad value={temp} onChange={setTemp} maxLength={4} />
            {err && <div className="text-red-700">{err}</div>}
          </div>
        </Modal>
      )}
    </div>
  );
}
