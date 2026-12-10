// P03-01 위 패널 줄 ①~④와 ⑤ 생산품목 (03 5.1절). 틀(PopMain)이 읽어 둔 `GET main`(ppStore)을 그린다. 이름 = 패널코드.
import { useState } from "react";
import { BigButton } from "../BigButton";
import { usePop } from "../context";
import { errMsg, selectWo } from "./ppApi";
import { lateText, openCardLine, pausedText, pctText, progressText, repText, showQty } from "./logic";
import { ctxWithPicked } from "../nc/ncLogic";
import { getPickedJoint, reloadMain, usePpMain } from "./ppStore";
import { ErrorLine } from "./ui";

const Muted = ({ children }: { children: React.ReactNode }) => <div className="text-base text-slate-500">{children}</div>;

/** ① 작업반: 이름, 투입유형, 산출유형, 아래 작은 글씨로 워크센터·반장 */
export function CrewPanel() {
  const m = usePpMain();
  if (!m?.crew) return <Muted>불러오는 중…</Muted>;
  const c = m.crew;
  return (
    <div>
      <div className="text-2xl font-bold">{c.name}</div>
      <div>투입유형: {c.input_kind_name ?? "—"}</div>
      <div>산출유형: {c.output_kind_name ?? "—"}</div>
      <Muted>{[c.wc_name, c.leader_name ? `반장 ${c.leader_name}` : null].filter(Boolean).join(" · ")}</Muted>
    </div>
  );
}

/** ② 조업시간: 주간/야간(조업외면 잔업), 시작시간, 진행시간, 휴게 중이면 휴게 시간, 오늘의 조업 패턴 */
export function ShiftPanel() {
  const m = usePpMain();
  if (!m) return <Muted>불러오는 중…</Muted>;
  const s = m.shift;
  return (
    <div>
      <div className="text-2xl font-bold">{s.label}</div>
      {s.on_break && s.break_label && <div className="font-semibold text-amber-700">{s.break_label}</div>}
      <div>시작시간 {s.start_time ?? "—"}</div>
      <div>진행시간 {s.elapsed_min}분</div>
      {s.pattern && <Muted>{s.pattern}</Muted>}
    </div>
  );
}

/** ③ 작업자: 대표 작업자 + 외 n명. 누르면 P03-03 */
export function WorkersPanel() {
  const m = usePpMain();
  const { openDialog } = usePop();
  if (!m) return <Muted>불러오는 중…</Muted>;
  const w = m.workers;
  const roles = Array.from(new Set(w.rows.map((r) => r.role_name).filter(Boolean)));
  return (
    <button type="button" className="block w-full text-left" onClick={() => openDialog("P03-03")}>
      <div className="text-2xl font-bold">{repText(w.rep_name, w.others)}</div>
      {roles.length > 0 && <Muted>({roles.join(" · ")})</Muted>}
      {w.target === "ready" && <Muted>시작할 작업자</Muted>}
      <div className="mt-1 inline-block rounded border border-slate-400 px-3 py-1 text-base font-semibold">작업자</div>
    </button>
  );
}

/** ④ 열린 작업: 이 작업반의 열린 실적 목록. 누르면 그 작업지시를 고른다 */
export function OpenPanel() {
  const m = usePpMain();
  const [err, setErr] = useState("");
  if (!m) return <Muted>불러오는 중…</Muted>;
  if (m.open_cards.length === 0) return <Muted>열린 작업이 없습니다.</Muted>;
  const cur = m.selected?.wo.wo_seq;
  const pick = async (woSeq: number) => {
    if (woSeq === cur) return;
    setErr("");
    try { await selectWo(woSeq); await reloadMain(woSeq); } catch (e) { setErr(errMsg(e)); }
  };
  return (
    <div className="space-y-1">
      <ErrorLine msg={err} />
      {m.open_cards.map((c) => (
        <button
          key={c.result_seq}
          type="button"
          onClick={() => void pick(c.wo_seq)}
          className={`block w-full rounded border px-2 py-1 text-left text-base ${c.wo_seq === cur ? "border-sky-600 bg-sky-50" : "border-slate-300 bg-white"} ${c.paused ? "text-amber-800" : ""}`}
        >
          <div className={c.mine ? "font-bold" : ""}>{openCardLine(c)}</div>
          <div className="text-sm text-slate-500">{c.term_no ?? ""}{c.mine ? " · 내 작업" : ""}{c.is_overtime ? " · 잔업" : ""}{c.paused ? ` · ${pausedText(c)}` : ""}</div>
        </button>
      ))}
    </div>
  );
}

/** ⑤ 생산품목: 칸 · 수량 · 버튼 넷 */
export function ItemPanel() {
  const m = usePpMain();
  const { openDialog } = usePop();
  const [msg, setMsg] = useState("");
  if (!m) return <Muted>불러오는 중…</Muted>;
  const sel = m.selected;
  const selectBtn = <BigButton key="select" onClick={() => openDialog("P03-02")}>생산품목 선택</BigButton>;
  if (!sel) return <div className="flex flex-wrap items-center gap-3"><span className="text-slate-500">생산품목을 고르세요.</span>{selectBtn}</div>;

  const { wo, qty, buttons } = sel;
  const paused = !!sel.result?.paused;
  const stopEnabled = buttons.stop.enabled || (buttons.resume.enabled && paused);
  const openStd = () => {
    setMsg("");
    if (sel.std_docs.length === 0) { setMsg("이 작업지시의 작업표준서가 없습니다."); return; }
    openDialog("P01-04", { item: wo.item_no ?? undefined, proc: wo.proc_cd ?? undefined, wc: m.crew?.wc_cd ?? undefined, kind: "작업표준서", ctx: wo.erp_wo_no });
  };
  const Cell = ({ k, v }: { k: string; v: React.ReactNode }) => <div className="min-w-0"><span className="text-slate-500">{k} </span><span className="break-words font-semibold">{v ?? "—"}</span></div>;

  return (
    <div className="space-y-1 text-lg">
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-0 text-xl font-bold">
        <span>{wo.erp_wo_no}</span>
        <span className={wo.is_stopped ? "text-red-700" : ""}>{wo.status_name}</span>
        <span className="text-base font-normal text-slate-600">예정 {wo.plan_start?.slice(5, 10) ?? "—"}~{wo.plan_end?.slice(5, 10) ?? "—"}</span>
        {wo.late_name && <span className="text-base font-semibold text-red-700">{lateText(wo.late_name, wo.late_days)}</span>}
      </div>
      <div className="grid grid-cols-1 gap-x-6 gap-y-0 md:grid-cols-3">
        <Cell k="품목코드" v={wo.item_no} />
        <Cell k="LOT NO" v={wo.lot_pending ? "채번 전" : wo.lot_no} />
        <Cell k="규격" v={wo.spec} />
        <Cell k="상대품번" v={wo.drawing_no} />
        <Cell k="품목군" v={wo.item_group} />
        <Cell k="경로명" v={wo.route_name} />
        <div className="md:col-span-2"><Cell k="품명" v={wo.disp_name} /></div>
        <Cell k="비고" v={wo.remark_text} />
      </div>
      <div className="flex flex-wrap items-center gap-x-5 font-semibold">
        <span>계획 {showQty(qty.plan_qty)}</span>
        <span>양품 {showQty(qty.good_qty)}</span>
        <span>불량 {showQty(qty.bad_qty)}</span>
        <span>진행률 {pctText(qty.progress_pct)}</span>
        {qty.panel_progress && <span className="text-sky-800">{progressText(qty.panel_progress)}</span>}
        {sel.result?.paused && <span className="rounded bg-amber-500 px-2 text-slate-900">{pausedText(sel.result)}</span>}
      </div>
      {!wo.start_ok && !sel.result && wo.start_message && <div className="text-base text-amber-800">시작할 수 없음: {wo.start_message}</div>}
      {msg && <div className="text-base text-amber-800">{msg}</div>}
      <div className="flex flex-wrap gap-2 pt-1">
        <BigButton onClick={() => openDialog("P05-07", ctxWithPicked(sel.ncr_ctx, getPickedJoint(sel.wo.wo_seq)))}>부적합관리</BigButton>
        <BigButton disabled={!stopEnabled} title={stopEnabled ? "" : buttons.stop.reason ?? ""} onClick={() => openDialog("P03-04")}>작업정지</BigButton>
        <BigButton onClick={openStd}>작업표준서</BigButton>
        {selectBtn}
        {!stopEnabled && <span className="self-center text-base text-slate-500">{buttons.stop.reason ?? ""}</span>}
      </div>
    </div>
  );
}
