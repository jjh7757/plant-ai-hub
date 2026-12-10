// P05-01 품질검사 패널 QI_POINT (05 5.1절) — ⑦ 품질검사 자리, 모든 공정.
//  머리 줄(작업지시·공정·ITP·H 대기) · 자주·순회 격자 · ITP 포인트 · 검사 항목 · 버튼([검사기준서] [검사 요청] [입회 기록] 자주·순회검사 입력).
// 틀이 준 `state`(messages·progress·block_codes)는 패널 안에서 그린다. 처리 뒤에는 `reload`로 POP 메인이 다시 읽게 한다.
// 자주·순회검사 입력(P05-03)은 SelfInspDialog가 연다 — 이 패널은 창 id와 ctx({wo_seq, mode, stage})만 넘긴다.
import { useCallback, useEffect, useState } from "react";
import { BigButton } from "../BigButton";
import { usePop } from "../context";
import type { PopPanelProps } from "../panels";
import { useMainPoll, usePpMain } from "../pp/ppStore";
import { ErrorLine, Td, Th } from "../pp/ui";
import { gridCellCls, gridCellText, isBlockingPoint, kindStyle, panelButtons, statusCls, mdhm } from "./logic";
import { errMsg, getPoint, type ActRow, type GridCell, type PointState, type PointView } from "./qiApi";

const STAGES = ["초물", "중물", "종물"] as const;

function KindBadge({ kind }: { kind: string | null }) {
  const k = kindStyle(kind);
  return <span title={k.hint} className={`inline-block min-w-8 rounded px-1.5 text-center text-base font-bold ${k.cls}`}>{k.text}</span>;
}

function ActLine({ a }: { a: ActRow }) {
  const dim = a.shown_for || a.rework_only;
  return (
    <tr className={dim ? "bg-slate-50 text-slate-500" : ""}>
      <Td className="whitespace-nowrap">{a.sort_no}</Td>
      <Td>
        <div className="font-semibold">{a.act_name}{a.insp_item_name ? ` (${a.insp_item_name})` : ""}</div>
        {a.block_target_name && a.block_target_name !== "없음" && <div className="text-sm text-slate-500">막는 것: {a.block_target_name}</div>}
        {a.shown_for && <div className="text-sm text-slate-500">{a.shown_for === "before" ? "앞 공정" : "다음 공정"} 작업지시 {a.wo_no ?? ""}의 막는 H</div>}
        {a.rework_only && <div className="text-sm text-slate-500">재작업지시에서</div>}
      </Td>
      <Td>
        <div className="flex flex-col gap-1">
          {a.points.map((p, i) => (
            <div key={`${p.insp_party_name}${i}`} className="flex flex-wrap items-center gap-2">
              <span>{p.insp_party_name}</span><KindBadge kind={p.point_kind_name} />
              {!a.rework_only && <span className={statusCls(p.status_name)}>{p.status_name ?? "미도래"}</span>}
              {p.insp_no && <span className="text-sm text-slate-600">{p.insp_no}</span>}
              {p.req_no && !p.insp_no && <span className="text-sm text-slate-600">{p.req_no}</span>}
              {p.done_at && <span className="text-sm text-slate-500">{mdhm(p.done_at)}</span>}
              {p.waive_reason && <span className="text-sm text-slate-500">({p.waive_reason})</span>}
              {isBlockingPoint(p.point_kind_name, p.status_name ?? "미도래") && !a.rework_only && <span className="text-sm font-semibold text-red-700">막는 중</span>}
            </div>
          ))}
        </div>
      </Td>
    </tr>
  );
}

export function PointPanel({ wo, state: frameState }: PopPanelProps) {
  const { worker, openDialog } = usePop();
  const main = usePpMain();
  const woSeq = wo?.wo_seq ?? null;
  const [v, setV] = useState<PointView | null>(null);
  const [err, setErr] = useState("");
  const [showSide, setShowSide] = useState(false);

  const mainPoll = useMainPoll();
  const load = useCallback(async (poll = false) => {
    if (!woSeq) return;
    try { setV(await getPoint(woSeq, poll)); setErr(""); } catch (e) { setErr(errMsg(e, "품질검사 정보를 받지 못했습니다.")); }
  }, [woSeq]);
  // 틀이 메인을 다시 읽어 state 객체가 바뀌면(창에서 요청·입회 뒤 포함) 패널도 다시 읽는다
  useEffect(() => { void load(mainPoll()); }, [load, frameState]);  // eslint-disable-line react-hooks/exhaustive-deps

  if (!woSeq) return <div className="text-slate-400">작업지시를 고르세요.</div>;
  if (!v) return <div className="text-slate-400">{err || "불러오는 중…"}</div>;

  const st: PointState = (frameState as unknown as PointState | null) ?? v.state;
  const btn = panelButtons(v.buttons, worker.funcs);
  const h = v.head;
  const mainPoints = v.points.filter((a) => !a.shown_for);
  const sidePoints = v.points.filter((a) => a.shown_for);

  const openStd = () => openDialog("P01-04", {
    item: (wo as { item_no?: string } | undefined)?.item_no ?? undefined, proc: h.proc_cd ?? undefined, wc: main?.crew?.wc_cd ?? undefined,
    kind: "검사기준서", ctx: h.erp_wo_no,
  });
  const openInput = (mode: "자주" | "순회", stage?: string) => openDialog("P05-03", { wo_seq: woSeq, mode, stage });
  const cellOpen = (mode: "자주" | "순회", stage: string, c: GridCell) => {
    const b = mode === "자주" ? btn.self_input : btn.round_input;
    if (b.show && b.enabled) openInput(mode, stage);
    else if (c.insp_no === null) setErr(mode === "자주" ? "자주검사 기능이 없습니다." : "순회검사 기능이 없습니다.");
  };

  return (
    <div className="space-y-3 text-base">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-lg font-semibold">
        <span>작업지시 {h.erp_wo_no}</span>
        <span>{h.proc_cd} {h.proc_name}</span>
        <span className={h.itp_ok ? "" : "rounded bg-red-100 px-2 text-red-700"}>{h.itp_ok ? `${h.itp_no ?? ""} Rev.${h.itp_rev ?? ""} ${h.itp_status_name ?? ""}` : h.itp_label}</span>
        <span className={h.hold.waiting ? "rounded bg-red-100 px-2 text-red-700" : "text-emerald-700"}>{h.hold.message}</span>
      </div>
      {h.hold.waiting && h.hold.points.length > 0 && (
        <ul className="rounded border border-red-200 bg-red-50 px-3 py-1 text-base text-red-800">
          {h.hold.points.map((p, i) => (
            <li key={`${p.run_seq ?? "n"}${i}`}>
              {p.act_no} {p.act_name} — {p.insp_party_name} {p.point_kind_name} {p.status_name ?? ""}{p.wo_no ? ` · 작업지시 ${p.wo_no}` : ""}{p.req_no ? ` · 요청 ${p.req_no}` : ""}
            </li>
          ))}
        </ul>
      )}

      <div className="flex flex-wrap items-center gap-2">
        {btn.std_doc.show && <BigButton disabled={!btn.std_doc.enabled} onClick={openStd}>검사기준서</BigButton>}
        {btn.request.show && <BigButton tone="primary" disabled={!btn.request.enabled} onClick={() => openDialog("P05-02", { wo_seq: woSeq })}>검사 요청</BigButton>}
        {btn.witness.show && <BigButton disabled={!btn.witness.enabled} onClick={() => openDialog("P05-08", { wo_seq: woSeq })}>입회 기록</BigButton>}
        {btn.self_input.show && <BigButton disabled={!btn.self_input.enabled} onClick={() => openInput("자주")}>자주검사 입력</BigButton>}
        {btn.round_input.show && <BigButton disabled={!btn.round_input.enabled} onClick={() => openInput("순회")}>순회검사 입력</BigButton>}
        {st.progress && <span className="ml-1 text-lg font-semibold text-sky-800">{st.progress.label} {st.progress.done}{st.progress.total !== null ? `/${st.progress.total}` : ""}</span>}
      </div>
      {[btn.std_doc, btn.request, btn.witness].filter((b) => b.show && !b.enabled && b.reason).map((b) => b.reason).filter((r, i, a) => a.indexOf(r) === i)
        .map((r) => <div key={r} className="text-sm text-slate-500">{r}</div>)}
      <ErrorLine msg={err} />

      <section>
        <div className="mb-1 text-lg font-semibold">자주·순회 검사</div>
        <table className="w-full table-fixed border-collapse text-left">
          <thead><tr><Th className="w-20"> </Th>{STAGES.map((s) => <Th key={s}>{s}{v.required_stages.includes(s) ? " ★" : ""}</Th>)}</tr></thead>
          <tbody>
            {v.grid.map((r) => (
              <tr key={r.mode}>
                <Td className="font-semibold">{r.mode}</Td>
                {STAGES.map((s) => {
                  const c = r.cells[s];
                  return (
                    <td key={s} className="border-b border-slate-200 p-0">
                      <button type="button" onClick={() => cellOpen(r.mode, s, c)} className={`min-h-14 w-full px-2 py-1 text-left text-lg active:brightness-90 ${gridCellCls(c)}`}>
                        {gridCellText(c)}
                      </button>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
        <div className="mt-1 text-sm text-slate-500">노란 칸은 공정완료에 필요한데 비었거나 합격이 아닌 칸입니다. 칸을 누르면 그 방식·시점으로 입력 창을 엽니다.</div>
      </section>

      <section>
        <div className="mb-1 text-lg font-semibold">ITP 포인트 (이 공정)</div>
        {!h.itp_ok ? (
          <div className="text-red-700">ITP 미확정 — 검사 항목만 보입니다.</div>
        ) : mainPoints.length === 0 ? (
          <div className="text-slate-500">이 공정의 ITP 활동이 없습니다.</div>
        ) : (
          <table className="w-full border-collapse text-left">
            <thead><tr><Th>순서</Th><Th>활동</Th><Th>주체 · 구분 · 진행</Th></tr></thead>
            <tbody>{mainPoints.map((a) => <ActLine key={a.act_seq} a={a} />)}</tbody>
          </table>
        )}
        {h.itp_ok && sidePoints.length > 0 && (
          <div className="mt-2">
            <BigButton tone="ghost" className="min-h-12 text-base" onClick={() => setShowSide((x) => !x)}>
              {showSide ? "▼" : "▶"} 앞·다음 공정의 막는 H {sidePoints.length}건
            </BigButton>
            {showSide && (
              <table className="w-full border-collapse text-left">
                <tbody>{sidePoints.map((a) => <ActLine key={`${a.act_seq}s`} a={a} />)}</tbody>
              </table>
            )}
          </div>
        )}
      </section>

      <section>
        <div className="mb-1 text-lg font-semibold">검사 항목 ({h.proc_cd})</div>
        {v.items.length === 0 ? <div className="text-slate-500">등록된 검사 항목이 없습니다.</div> : (
          <table className="w-full border-collapse text-left">
            <thead><tr><Th>검사항목</Th><Th>주체</Th><Th>입회구분</Th><Th>필수</Th><Th>최근 확정 결과</Th></tr></thead>
            <tbody>
              {v.items.map((i) => (
                <tr key={`${i.insp_item_seq}${i.insp_party_name}`}>
                  <Td>{i.insp_item_name} <span className="text-sm text-slate-500">{i.insp_item_cd}</span></Td>
                  <Td>{i.insp_party_name}</Td>
                  <Td>{i.witness_name ? <KindBadge kind={i.witness_name} /> : "—"}</Td>
                  <Td>{i.is_required ? "필수" : ""}</Td>
                  <Td>{i.last ? `${i.last.judge_name ?? ""} (${i.last.insp_no}${i.last.insp_date ? ` ${i.last.insp_date.slice(5, 10)}` : ""})` : <span className="text-slate-400">—</span>}</Td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {st.messages.map((m) => <div key={m} className="text-red-700">{m}</div>)}
      {st.block_codes.length > 0 && <div className="text-sm text-slate-500">공정완료를 막는 것: {st.block_codes.join(" · ")}</div>}
      {v.requests.length > 0 && (
        <section>
          <div className="mb-1 text-lg font-semibold">검사 요청</div>
          <ul className="space-y-0.5">
            {v.requests.slice(0, 5).map((r) => (
              <li key={r.req_seq}>{r.req_no} · {r.act_name ?? ""} · {r.target_text ?? r.target_kind ?? ""} · 희망 {mdhm(r.want_at)} · <b>{r.status_name}</b>{r.overdue ? " · 통지 기한 지남" : ""}</li>
            ))}
          </ul>
          <div className="text-sm text-slate-500">접수·반려·취소는 [검사 요청] 창에서 합니다.</div>
        </section>
      )}
    </div>
  );
}
