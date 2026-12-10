// P04-01 용접 패널 WD_WELD (04 5.1절) — ⑥ 작업조건 자리, 공정 P50.
//  머리 줄(작업지시·공정·일람표·진척·상태별 수) · [이음 QR]·[번호 입력] · 거르기 · [용접재료] [내 자격] [WPS 보기] · 이음 목록 ·
//  고른 이음 카드(모재·WPS·검사 요구·패스·취부·보수) · 버튼 [취부] [패스] [용접 완료] [보수 준비] · 용접사 줄 · 패널 state(messages·block_codes).
// 고른 이음은 패널 주소 `GET panel?wo=&joint=`에 실어 서버에 알린다. 취부·패스·완료·보수 준비는 창(P04-02~05)이 하고,
// 창이 처리한 뒤 `reloadMain()`을 부르면 틀이 메인을 다시 읽어 `state`가 바뀌므로 패널도 다시 읽는다(PointPanel과 같은 방식).
// 판정(막는 조건)은 서버가 하고 이 화면은 서버의 문구를 그대로 보인다.
import { useCallback, useEffect, useRef, useState } from "react";
import { BigButton } from "../BigButton";
import { Keypad } from "../Keypad";
import { Modal } from "../Modal";
import { usePop } from "../context";
import type { PopPanelProps } from "../panels";
import { errCode, errMsg } from "../pp/ppApi";
import { clearPickedJoint, setPickedJoint, useMainPoll, usePpMain } from "../pp/ppStore";
import { ErrorLine, InfoLine, Td, Th } from "../pp/ui";
import { popQs } from "../api";
import {
  cardButtons, countsText, DEFAULT_FILTERS, hhmm, jointStatusStyle, mdhm, nextActionCls, passDialogOpen, passDialogReason, progressText, qualText, repairText,
  saveBlockReason, stateMessages,
} from "./weldLogic";
import { getWeldPanel, getWpsView, scanCode, type JointCard, type JointRow, type ScanBase, type ScanJoint, type WeldPanelView, type WpsView } from "./weldApi";

/** 고른 이음을 작업지시별로 기억한다 — 메인이 다시 그려져 패널이 새로 만들어져도 고른 이음이 남는다 */
const pickedByWo = new Map<number, number>();

export function WeldPanel({ wo, state: frameState }: PopPanelProps) {
  const { worker, openDialog } = usePop();
  const main = usePpMain();
  const woSeq = wo?.wo_seq ?? null;
  const [view, setView] = useState<WeldPanelView | null>(null);
  const [filter, setFilter] = useState("할 일");
  const [joint, setJoint] = useState<number | null>(woSeq ? pickedByWo.get(woSeq) ?? null : null);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [scan, setScan] = useState("");
  const [keypad, setKeypad] = useState(false);
  const [cands, setCands] = useState<{ joint_seq: number; joint_no: string }[]>([]);
  const [wps, setWps] = useState<WpsView | null>(null);
  const woRef = useRef(woSeq);
  const mainPoll = useMainPoll();

  const load = useCallback(async (poll = false) => {
    if (!woSeq) return;
    try {
      setView(await getWeldPanel(woSeq, joint, filter, poll));
      setErr("");
    } catch (e) {
      // 고른 이음이 이 작업지시의 것이 아니면(작업지시를 바꾼 뒤) 고름을 풀고 다시 읽는다
      if (joint && errCode(e) === "not_found") { pickedByWo.delete(woSeq); setJoint(null); return; }
      setErr(errMsg(e, "용접 정보를 받지 못했습니다."));
    }
  }, [woSeq, joint, filter]);

  // 작업지시가 바뀌면 그 작업지시에서 고른 이음으로 바꾼다
  useEffect(() => {
    if (woRef.current !== woSeq) { woRef.current = woSeq; setJoint(woSeq ? pickedByWo.get(woSeq) ?? null : null); setView(null); setCands([]); }
  }, [woSeq]);
  // 틀이 메인을 다시 읽어 state 객체가 바뀌면(창에서 처리한 뒤·30초 타이머 포함) 패널도 다시 읽는다. 타이머 읽기였으면 poll로 부른다
  useEffect(() => { void load(mainPoll()); }, [load, frameState]);  // eslint-disable-line react-hooks/exhaustive-deps

  // 고른 이음을 [부적합관리]에 알린다(패널이 가진 값만). 고름이 풀리거나 작업지시가 바뀌면 지운다
  const vj = view?.selected?.joint;
  const vrev = view?.selected?.rev;
  useEffect(() => {
    if (!woSeq) return;
    if (joint && vj && vj.joint_seq === joint) setPickedJoint(woSeq, { joint_seq: vj.joint_seq, joint_no: vj.joint_no, defect_rev: vrev ?? vj.repair_rev ?? 0 });
    else if (!joint) clearPickedJoint(woSeq);  // 패널이 새로 만들어져 아직 못 읽은 동안은 앞서 알린 값을 둔다
  }, [woSeq, joint, vj?.joint_seq, vj?.joint_no, vrev]);  // eslint-disable-line react-hooks/exhaustive-deps

  const pick = (seq: number | null) => {
    if (woSeq) { if (seq) pickedByWo.set(woSeq, seq); else pickedByWo.delete(woSeq); }
    setJoint(seq); setCands([]);
  };

  const doScan = async (code: string) => {
    const t = code.trim();
    if (!t || !woSeq) return;
    setErr(""); setInfo(""); setCands([]);
    try {
      const r = await scanCode(t, woSeq);
      if (r.kind === "이음") {
        const j = r as ScanJoint;
        if (j.candidates && j.candidates.length > 0) { setCands(j.candidates); setInfo("끝 세 자리가 같은 이음이 여럿입니다. 고르십시오."); }
        else if (j.other_wo) setErr(`${j.joint_no ?? t}은(는) 이 작업지시의 이음이 아닙니다.`);
        else if (j.joint_seq) { pick(j.joint_seq); setFilter("모두"); }
        setScan("");
      } else {
        const b = r as ScanBase;
        setInfo(`${b.kind} ${b.no} · ${b.item_name ?? b.item_no ?? ""} · 용해 ${b.heat ?? "—"} · P번호 ${b.p_no ?? "—"}${b.inputted ? " · 이 작업지시에 투입됨" : ""} — 모재는 [취부] 창에서 읽습니다.`);
        setScan("");
      }
    } catch (e) { setErr(errMsg(e, "읽은 글을 찾지 못했습니다.")); }
  };

  const openWps = async () => {
    if (!woSeq || !joint) return;
    setErr("");
    try { setWps(await getWpsView(joint, woSeq)); } catch (e) { setErr(errMsg(e, "WPS를 열지 못했습니다.")); }
  };

  if (!woSeq) return <div className="text-slate-400">작업지시를 고르세요.</div>;
  if (!view) return <div className="text-slate-400">{err || "불러오는 중…"}</div>;

  const h = view.head;
  const st = (frameState as unknown as typeof view.state | null) ?? view.state;
  const card = view.selected;
  const blockReason = saveBlockReason(st, !!view.open_result);
  const btn = cardButtons(card?.buttons, worker.funcs, h.is_rework, blockReason);
  const dlg = (id: string) => openDialog(id, { wo_seq: woSeq, joint_seq: card?.joint.joint_seq });
  const reasons = [btn.fitup, btn.pass, btn.complete, btn.repair_prep].filter((b) => b.show && !b.enabled && b.reason).map((b) => b.reason as string)
    .concat(card && btn.pass.show && !passDialogOpen(btn) ? [passDialogReason(btn) ?? ""] : []).filter((r, i, a) => !!r && a.indexOf(r) === i);
  const filters = view.filters.length > 0 ? view.filters : DEFAULT_FILTERS;
  const msgs = stateMessages(st);
  const cnt = countsText(h.counts);
  const openDrawing = () => openDialog("P01-04", {
    item: (wo as { item_no?: string } | undefined)?.item_no ?? undefined, proc: h.proc_cd ?? undefined, wc: main?.crew?.wc_cd ?? undefined, kind: "도면", ctx: h.erp_wo_no,
  });

  return (
    <div className="space-y-3 text-base">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-lg font-semibold">
        <span>용접 패널 · {h.erp_wo_no} {h.proc_cd ?? ""}</span>
        <span className={h.weldmap?.status_name === "확정" ? "text-emerald-700" : "rounded bg-red-100 px-2 text-red-700"}>
          {h.weldmap ? `일람표 ${h.weldmap.status_name ?? ""}${h.weldmap.confirmed_by_name ? `(${h.weldmap.confirmed_by_name} ${(h.weldmap.confirmed_at ?? "").slice(5, 10)})` : ""}` : "일람표 없음"}
        </span>
        {st.progress && <span className="text-sky-800">{progressText(st.progress)}</span>}
        {cnt && <span className="text-amber-800">{cnt}</span>}
        {h.rework && <span className="rounded bg-orange-100 px-2 text-orange-800">{h.rework.text}</span>}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <input
          value={scan}
          placeholder="이음 QR 또는 번호"
          aria-label="이음 QR 또는 번호"
          onChange={(e) => setScan(e.target.value.toUpperCase())}
          onKeyDown={(e) => { if (e.key === "Enter") void doScan(scan); }}
          className="h-14 w-64 rounded-lg border-2 border-slate-400 bg-white px-3 text-xl"
        />
        <BigButton disabled={!scan.trim()} onClick={() => void doScan(scan)}>이음 QR</BigButton>
        <BigButton onClick={() => setKeypad(true)}>번호 입력</BigButton>
        <BigButton onClick={() => openDialog("P04-06", { wo_seq: woSeq })}>용접재료</BigButton>
        <BigButton onClick={() => openDialog("P04-08")}>내 자격</BigButton>
        <BigButton disabled={!joint} onClick={() => void openWps()}>WPS 보기</BigButton>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-base font-semibold text-slate-600">거르기</span>
        {filters.map((f) => <BigButton key={f} tone={f === view.filter ? "primary" : "neutral"} className="min-h-12 px-4 text-lg" onClick={() => setFilter(f)}>{f}</BigButton>)}
      </div>
      {cands.length > 0 && (
        <div className="flex flex-wrap gap-2">{cands.map((c) => <BigButton key={c.joint_seq} tone="primary" onClick={() => { pick(c.joint_seq); setFilter("모두"); setInfo(""); }}>{c.joint_no}</BigButton>)}</div>
      )}
      <ErrorLine msg={err} />
      <InfoLine msg={info} />

      <section>
        <div className="mb-1 text-lg font-semibold">이음 목록 ({view.joints.length})</div>
        {view.joints.length === 0 ? (
          <div className="text-slate-500">{filter === "모두" ? "이 작업지시의 대상 이음이 없습니다." : `'${filter}'에 해당하는 이음이 없습니다.`}</div>
        ) : (
          <div className="max-h-72 overflow-auto rounded border border-slate-300">
            <table className="w-full border-collapse text-left">
              <thead className="sticky top-0"><tr><Th>이음번호</Th><Th>시트·위치</Th><Th>유형</Th><Th>WPS</Th><Th>상태</Th><Th>차수</Th><Th>용접사</Th><Th>다음</Th></tr></thead>
              <tbody>{view.joints.map((r) => <JointLine key={r.joint_seq} r={r} on={r.joint_seq === joint} onPick={() => pick(r.joint_seq)} />)}</tbody>
            </table>
          </div>
        )}
      </section>

      {card && (
        <JointCardView card={card} rework={h.is_rework} onDrawing={openDrawing} />
      )}

      {card && (
        <div className="flex flex-wrap items-center gap-2">
          {btn.fitup.show && <BigButton tone="primary" disabled={!btn.fitup.enabled} onClick={() => dlg("P04-02")}>취부</BigButton>}
          {btn.pass.show && <BigButton tone="primary" disabled={!passDialogOpen(btn)} onClick={() => dlg("P04-03")}>패스</BigButton>}
          {btn.complete.show && <BigButton tone="primary" disabled={!btn.complete.enabled} onClick={() => dlg("P04-04")}>용접 완료</BigButton>}
          {btn.repair_prep.show && <BigButton tone="primary" disabled={!btn.repair_prep.enabled} onClick={() => dlg("P04-05")}>보수 준비</BigButton>}
        </div>
      )}
      {reasons.map((r) => <div key={r} className="text-sm text-slate-500">{r}</div>)}
      {!card && <div className="text-slate-500">이음을 고르거나 QR을 읽으십시오.</div>}

      <section>
        <div className="mb-1 text-lg font-semibold">용접사 (이 실적에 용접사로 든 사람)</div>
        {view.welders.length === 0 ? <div className="text-slate-500">용접사가 없습니다.</div> : (
          <ul className="space-y-0.5">
            {view.welders.map((w) => (
              <li key={w.worker_seq}>
                <b>{w.worker_name}</b> {w.stamp_no ?? ""} <span className="text-sm text-slate-500">({w.source})</span> · {qualText(w.quals) || <span className="text-slate-400">자격 없음</span>}
              </li>
            ))}
          </ul>
        )}
      </section>

      {msgs.map((m) => <div key={m} className="text-red-700">{m}</div>)}
      {st.block_codes.length > 0 && <div className="text-sm text-slate-500">공정완료를 막는 것: {st.block_codes.join(" · ")}</div>}

      {keypad && (
        <Modal title="이음 번호 입력" footer={<BigButton onClick={() => setKeypad(false)}>닫기</BigButton>}>
          <div className="flex flex-col items-center gap-2">
            <div className="text-base text-slate-600">이음번호 끝 세 자리만 넣어도 됩니다.</div>
            <Keypad label="이음번호" value={scan} onChange={setScan} maxLength={3} onEnter={() => { setKeypad(false); void doScan(scan); }} />
          </div>
        </Modal>
      )}
      {wps && <WpsViewer v={wps} woNo={h.erp_wo_no} onClose={() => setWps(null)} />}
    </div>
  );
}

function JointLine({ r, on, onPick }: { r: JointRow; on: boolean; onPick: () => void }) {
  const s = jointStatusStyle(r.status_name, r.status_text);
  return (
    <tr onClick={onPick} className={`cursor-pointer active:bg-slate-100 ${on ? "bg-sky-100" : ""}`}>
      <Td className="whitespace-nowrap font-semibold">{r.joint_no}</Td>
      <Td className="whitespace-nowrap">{r.sheet_no ? `시트${r.sheet_no} ` : ""}{r.location ?? ""}</Td>
      <Td>{r.jt_abbr ?? ""}</Td>
      <Td className="whitespace-nowrap">{r.wps_text ?? ""}</Td>
      <Td><span className={`inline-block rounded px-2 text-base font-semibold ${s.cls}`}>{s.text}</span>{r.open_pass && <span className="ml-1 text-sm text-red-700">진행 중</span>}{!r.open_pass && r.pass_count > 0 && !r.welded && <span className="ml-1 text-sm text-slate-500">{r.pass_count}패스</span>}</Td>
      <Td>{repairText(r.repair_rev)}</Td>
      <Td>{r.last_stamp ?? ""}</Td>
      <Td className={nextActionCls(r.next_action, r.blocked)}>{r.next_action}{r.blocked && r.block_reason ? <div className="text-sm font-normal">{r.block_reason}</div> : null}</Td>
    </tr>
  );
}

function JointCardView({ card, rework, onDrawing }: { card: JointCard; rework: boolean; onDrawing: () => void }) {
  const j = card.joint;
  const w = card.wps;
  const s = jointStatusStyle(j.status_name);
  const base = (label: string, b: JointCard["base_a"]) => (
    <span>{label} {b ? <><b>{b.no ?? "—"}</b> (용해 {b.heat ?? "—"} · {b.p_no ? `P${b.p_no.replace(/^P/i, "")}` : "P번호 없음"})</> : <span className="text-red-700">없음 — [취부]에서 읽음</span>}</span>
  );
  return (
    <section className="space-y-1 rounded-lg border-2 border-sky-300 bg-sky-50/40 p-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-lg">
        <b className="text-xl">{j.joint_no}</b>
        <span className={`rounded px-2 font-semibold ${s.cls}`}>{s.text}</span>
        <span>{repairText(card.rev)}</span>
        <span>{j.jt_abbr ?? ""} {j.jt_name ?? ""}</span>
        <button type="button" onClick={onDrawing} className="rounded border border-slate-400 bg-white px-2 text-base text-sky-800 underline active:bg-slate-200">
          도면 {j.drawing_no ?? "—"} 시트{j.sheet_no ?? "—"} 위치 {j.location ?? "—"}
        </button>
        <span>자세 {j.weld_position ?? "—"} · Ø{j.od_mm ?? "—"} × {j.thk_mm ?? "—"}t</span>
        {j.is_void && <span className="rounded bg-red-100 px-2 text-red-700">무효</span>}
      </div>
      <div className="flex flex-wrap gap-x-6">{base("모재 A", card.base_a)}{base("모재 B", card.base_b)}</div>
      <div>
        <b>{w.text ?? "WPS 없음"}</b>{w.combo_no && <> 조합 {w.combo_no}: {w.filler_class ?? ""}</>}
        {w.preheat_min_c != null && <> · 예열 ≥ {w.preheat_min_c}°C</>}{w.interpass_max_c != null && <> · 층간 ≤ {w.interpass_max_c}°C</>}
        {" · "}PWHT {w.pwht_req ? "있음" : "없음"}{w.purge_required && " · 내부 퍼지"}
        {w.status_name && w.status_name !== "유효" && <span className="ml-1 rounded bg-red-100 px-1 text-red-700">WPS {w.status_name}</span>}
      </div>
      {w.layers.length > 0 && (
        <div className="text-sm text-slate-600">층: {w.layers.map((l) => `${l.layer_kind_name ?? ""} ${l.process ?? ""}${l.filler_class ? ` ${l.filler_class}` : ""}${l.filler_dia_text ? ` Ø${l.filler_dia_text}` : ""}`).join(" / ")}</div>
      )}
      <div>
        검사 요구 {repairText(card.rev)}:{" "}
        {card.nde.length === 0 ? <span className="text-slate-500">없음</span> : card.nde.map((n, i) => (
          <span key={n.nde_seq}>{i > 0 && " · "}{n.insp_item_cd} {n.extent_pct != null ? `${n.extent_pct}%` : ""} {n.stage_name ?? ""} — <b className={n.req_status_name === "불합격" ? "text-red-700" : ""}>{n.req_status_name}</b>{n.insp_no ? `(${n.insp_no})` : ""}</span>
        ))}
      </div>
      {card.repair && (
        <div className="rounded bg-orange-50 px-2 py-1 text-orange-900">
          보수 R{card.repair.repair_rev} · {card.repair.ncr_no ?? ""} · {card.repair.status_name ?? ""}
          {card.repair.exc_judge_name ? ` · 결함 제거 확인 ${card.repair.exc_judge_name}` : rework ? " · 결함 제거 확인 전" : ""}
          {card.repair.over_limit && <b className="ml-1 text-red-700"> 보수 차수 한도 초과 — 승인 {card.repair.over_approval_name ?? "대기"}</b>}
        </div>
      )}
      <div>
        <div className="text-base font-semibold text-slate-600">취부</div>
        {card.fitups.length === 0 ? <div className="text-slate-500">취부 기록 없음</div> : (
          <ul>{card.fitups.map((f) => (
            <li key={f.fitup_seq} className="text-base">
              {mdhm(f.at)} · 간격 {f.gap_mm ?? "—"} · 단차 {f.hilo_mm ?? "—"}{f.bevel_deg ? ` · 개선 ${f.bevel_deg}°` : ""} · <b className={f.judge_name === "불합격" ? "text-red-700" : ""}>{f.judge_name}</b>{f.is_refit ? " (재취부)" : ""}{f.tack_pass_seq ? " · 가용접 함" : ""}
            </li>
          ))}</ul>
        )}
      </div>
      <div>
        <div className="text-base font-semibold text-slate-600">패스 {card.weld_status_name ? `(용접 ${card.weld_status_name})` : ""}</div>
        {card.passes.length === 0 ? <div className="text-slate-500">패스 없음</div> : (
          <table className="w-full border-collapse text-left">
            <thead><tr><Th>번호</Th><Th>층</Th><Th>용접사</Th><Th>프로세스</Th><Th>재료 Lot</Th><Th>예열·층간</Th><Th>시작~끝</Th><Th>상태</Th></tr></thead>
            <tbody>
              {card.passes.map((p) => (
                <tr key={p.pass_seq} className={p.status_name === "진행" ? "bg-red-50 font-semibold text-red-800" : p.status_name === "취소" ? "text-slate-400 line-through" : ""}>
                  <Td>{p.pass_no}</Td><Td>{p.layer_kind_name}</Td><Td>{p.stamp ?? ""}</Td><Td>{p.process ?? ""}</Td><Td>{p.tag_no ?? ""}</Td>
                  <Td>{p.preheat_c != null ? `${p.preheat_c}°C` : ""}{p.interpass_c != null ? ` ${p.interpass_c}°C` : ""}</Td>
                  <Td className="whitespace-nowrap">{hhmm(p.start_at)}~{p.end_at ? hhmm(p.end_at) : ""}</Td><Td>{p.status_name}</Td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}

/** [WPS 보기]: 01 `attach_get`의 화면 보기. 서버가 워터마크를 넣은 쪽 이미지(PNG)만 보내고 열람 기록은 01이 남긴다. 인쇄·내려받기 버튼은 없다 */
function WpsViewer({ v, woNo, onClose }: { v: WpsView; woNo: string; onClose: () => void }) {
  const [page, setPage] = useState(1);
  const [last, setLast] = useState<number | null>(null);
  const { worker, terminal } = usePop();
  const canShow = v.mode === "화면보기" && !!v.url;
  const src = canShow ? `${(v.url as string).replace(/\/pages\/\d+$/, "")}/pages/${page}${popQs({ ctx: woNo })}` : "";
  const mark = v.watermark ?? `${worker.name} ${worker.emp_no} ${terminal.term.term_no}`;
  return (
    <Modal title={`WPS ${v.wps_no ?? ""} Rev.${v.rev_no ?? ""}`} wide footer={<BigButton onClick={onClose}>닫기</BigButton>}>
      {!canShow && <div role="alert" className="text-red-700">{v.mode === "거부" ? `볼 수 없는 문서입니다.${v.reason ? ` (${v.reason})` : ""}` : "이 파일은 화면으로 볼 수 없습니다."}</div>}
      {canShow && (
        <div className="flex flex-col gap-2">
          <div className="flex items-center gap-2">
            <BigButton disabled={page <= 1} onClick={() => setPage(page - 1)}>이전 쪽</BigButton>
            <span className="px-2">{page}{last ? ` / ${last}` : ""}</span>
            <BigButton disabled={last !== null && page >= last} onClick={() => setPage(page + 1)}>다음 쪽</BigButton>
            <span className="text-base text-slate-500">{v.file_name}</span>
          </div>
          <div className="relative max-h-[60vh] overflow-auto rounded border border-slate-400 bg-slate-200" onContextMenu={(e) => e.preventDefault()}>
            <img
              src={src} alt={`WPS ${page}쪽`} draggable={false} className="block w-full"
              onError={() => { if (page > 1) { setLast(page - 1); setPage(page - 1); } }}
            />
            <div aria-hidden className="pointer-events-none absolute inset-0 overflow-hidden opacity-20">
              <div className="-rotate-30 grid gap-16 text-2xl font-bold text-slate-700" style={{ gridTemplateColumns: "repeat(4, max-content)", width: "200%", marginLeft: "-40%", marginTop: "10%" }}>
                {Array.from({ length: 40 }, (_, i) => <span key={i} className="whitespace-nowrap">{mark}</span>)}
              </div>
            </div>
          </div>
        </div>
      )}
    </Modal>
  );
}
