// P03-08 작업이력 탭 (03 5.9절). 오늘 근무일의 실적(접어 둠)과 사건(펼침)을 시간순으로 보인다.
// 버튼: [정정·취소](P03-11), [반장 확인](그 작업반 반장), [자세히].
import { useCallback, useEffect, useMemo, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import { usePop } from "../context";
import { confirmResults, errMsg, getHistory, getResult, type EventRow, type ResultDetail, type ResultRow } from "./ppApi";
import { hm, mdhm, repText } from "./logic";
import { reloadMain, useMainPoll, usePpMain } from "./ppStore";
import { ErrorLine, InfoLine, Td, Th } from "./ui";

type Scope = "wo" | "crew" | "mine";
const SCOPES: { id: Scope; label: string }[] = [{ id: "wo", label: "이 작업지시" }, { id: "crew", label: "오늘 작업반" }, { id: "mine", label: "내 실적" }];

type Line = { at: string; kind: "실적"; r: ResultRow } | { at: string; kind: "사건"; e: EventRow };

export function HistoryTab() {
  const { openDialog } = usePop();
  const m = usePpMain();
  const wo = m?.selected?.wo.wo_seq ?? null;
  const [scope, setScope] = useState<Scope>("wo");
  const [data, setData] = useState<Awaited<ReturnType<typeof getHistory>> | null>(null);
  const [cur, setCur] = useState<number | null>(null);
  const [checked, setChecked] = useState<Set<number>>(new Set());
  const [detail, setDetail] = useState<ResultDetail | null>(null);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);
  const stamp = `${m?.tabs.history.today_events ?? ""}|${m?.tabs.results.open_count ?? ""}`;

  const mainPoll = useMainPoll();
  const load = useCallback(async (poll = false) => {
    if (scope === "wo" && wo === null) { setData(null); return; }
    try { setData(await getHistory(scope, wo, poll)); setErr(""); } catch (e) { setErr(errMsg(e)); }
  }, [scope, wo]);
  useEffect(() => { void load(mainPoll()); }, [load, stamp]);  // eslint-disable-line react-hooks/exhaustive-deps

  const lines = useMemo<Line[]>(() => {
    if (!data) return [];
    const a: Line[] = [
      ...data.results.map((r) => ({ at: r.start_at, kind: "실적" as const, r })),
      ...data.events.map((e) => ({ at: e.occurred_at, kind: "사건" as const, e })),
    ];
    return a.sort((x, y) => (x.at < y.at ? 1 : x.at > y.at ? -1 : 0));
  }, [data]);

  const toggle = (id: number) => setChecked((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  const confirmAll = async () => {
    const ids = Array.from(checked);
    if (ids.length === 0) return;
    setBusy(true); setErr(""); setInfo("");
    try { const r = await confirmResults(ids[0], ids); setInfo(`${r.count}건을 확인했습니다.`); setChecked(new Set()); await load(); void reloadMain(); }
    catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };
  const showDetail = async () => {
    if (cur === null) return;
    try { setDetail(await getResult(cur)); } catch (e) { setErr(errMsg(e)); }
  };

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        {SCOPES.map((s) => <BigButton key={s.id} className="min-h-12" tone={s.id === scope ? "primary" : "neutral"} onClick={() => setScope(s.id)}>{s.label}</BigButton>)}
        <span className="text-base text-slate-500">{data ? `근무일 ${data.work_date}` : ""}</span>
        <span className="ml-auto flex flex-wrap gap-2">
          <BigButton className="min-h-12" disabled={cur === null} onClick={() => openDialog("P03-11", { result_seq: cur })}>정정·취소</BigButton>
          <BigButton className="min-h-12" disabled={cur === null} onClick={() => void showDetail()}>자세히</BigButton>
          {data?.can_confirm && <BigButton className="min-h-12" tone="primary" disabled={checked.size === 0 || busy} onClick={() => void confirmAll()}>반장 확인 ({checked.size})</BigButton>}
        </span>
      </div>
      <ErrorLine msg={err} /><InfoLine msg={info} />
      {scope === "wo" && wo === null ? <div className="text-slate-400">생산품목을 고르세요.</div> : (
        <table className="w-full border-collapse">
          <thead>
            <tr>{data?.can_confirm && <Th></Th>}<Th>시간</Th><Th>구분</Th><Th>수량(양품/불량)</Th><Th>결과</Th><Th>실적번호</Th><Th>작업자</Th><Th>정지(분)</Th><Th>확인</Th></tr>
          </thead>
          <tbody>
            {lines.length === 0 && <tr><Td className="text-slate-500">이력이 없습니다.</Td></tr>}
            {lines.map((l) => l.kind === "실적" ? (
              <tr
                key={`r${l.r.result_seq}`}
                onClick={() => setCur(l.r.result_seq)}
                className={`cursor-pointer ${cur === l.r.result_seq ? "bg-sky-100" : "bg-white"} ${l.r.auto_or_force ? "text-orange-700" : ""} ${l.r.status_name === "취소" ? "text-slate-400 line-through" : ""}`}
              >
                {data?.can_confirm && <Td><input type="checkbox" className="h-7 w-7" checked={checked.has(l.r.result_seq)} onClick={(e) => e.stopPropagation()} onChange={() => toggle(l.r.result_seq)} /></Td>}
                <Td className="whitespace-nowrap">{hm(l.r.start_at)}~{l.r.end_at ? hm(l.r.end_at) : ""}</Td>
                <Td className="font-semibold">실적</Td>
                <Td>{l.r.good_qty ?? "0"} / {l.r.bad_qty ?? "0"}</Td>
                <Td>{[l.r.status_name, l.r.close_kind_name, l.r.is_proc_done ? "공정완료" : null, l.r.send_state_name].filter(Boolean).join(" · ")}</Td>
                <Td>{l.r.result_no}</Td>
                <Td>{repText(l.r.rep_name, Math.max(0, (l.r.worker_cnt ?? 1) - 1))}</Td>
                <Td>{l.r.stop_min ?? ""}</Td>
                <Td>{l.r.confirmed_by_name ?? ""}</Td>
              </tr>
            ) : (
              <tr key={`e${l.e.event_seq}`} className="bg-slate-50 text-slate-700">
                {data?.can_confirm && <Td></Td>}
                <Td className="whitespace-nowrap">{hm(l.e.occurred_at)}</Td>
                <Td>{l.e.event_kind_name}</Td>
                <Td>{l.e.good_qty || l.e.bad_qty ? `${l.e.good_qty ?? "0"} / ${l.e.bad_qty ?? "0"}` : ""}</Td>
                <Td>{l.e.detail ?? ""}</Td>
                <Td>{l.e.result_no ?? ""}</Td>
                <Td>{l.e.worker_name ?? ""}</Td>
                <Td></Td><Td></Td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {detail && (
        <Modal title={`실적 ${detail.result_no} 자세히`} wide onClose={() => setDetail(null)}>
          <div className="space-y-3 text-lg">
            <div>{detail.erp_wo_no} · {detail.status_name}{detail.close_kind_name ? ` · ${detail.close_kind_name}` : ""} · 시작 {mdhm(detail.start_at)} · 종료 {mdhm(detail.end_at)} · 작업시간 {detail.work_min ?? ""}분 · 공수 {detail.labor_hr ?? ""}</div>
            <div>양품 {detail.good_qty ?? "0"} · 불량 {detail.bad_qty ?? "0"} · 송신 {detail.send_state_name ?? "—"} · 묶인 기록 {detail.linked_count}건 · 투입 {detail.input_count}건</div>
            <div>
              <div className="font-bold">작업자</div>
              <ul className="list-disc pl-6">{detail.workers.map((w) => <li key={w.serl}>{w.worker_name}{w.is_rep ? "(대표)" : ""} {hm(w.from_at)}~{w.to_at ? hm(w.to_at) : ""} {w.work_min !== null ? `${w.work_min}분` : ""}</li>)}</ul>
            </div>
            {detail.stops.length > 0 && (
              <div>
                <div className="font-bold">정지</div>
                <ul className="list-disc pl-6">{detail.stops.map((s) => <li key={s.stop_seq}>{s.stop_reason_name} {hm(s.from_at)}~{s.to_at ? hm(s.to_at) : ""} {s.stop_min ?? ""}분{s.memo ? ` (${s.memo})` : ""}</li>)}</ul>
              </div>
            )}
            {detail.linked.length > 0 && <div>묶인 기록: {detail.linked.map((l) => `${l.label} ${l.count}건`).join(", ")}</div>}
            {detail.outbox.length > 0 && <div>송신: {detail.outbox.map((o) => `${o.if_no} 순번 ${o.seq_no ?? "-"} ${o.state_name}${o.last_error ? `(${o.last_error})` : ""}`).join(" · ")}</div>}
          </div>
        </Modal>
      )}
    </div>
  );
}
