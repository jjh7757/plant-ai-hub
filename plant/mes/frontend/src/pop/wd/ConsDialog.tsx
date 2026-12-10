// P04-06 용접재료 불출·반납 창 (04 5.6절, 7.7절). POP 용접 패널(P04-01)의 [용접재료] 버튼이 연다.
//  탭 [불출]: 식별표 QR → 재료·건조 상태·불출 가능 수량 / 받는 용접사 · 작업지시 · 수량(키패드) · 휴대 건조통 번호 → [불출 저장]
//  탭 [반납]: 사용중·한도초과 불출 → 고름 → 반납 수량·폐기 수량·재건조 필요·메모 → [반납 저장] [폐기]
//  탭 [이 작업반]: 오늘 불출 목록과 상태, 한도까지 남은 분
//  탭 [건조]: 같은 식별표의 건조·보관 투입·꺼냄 기록(5.17절 ⑤)
// 막는 조건(대조완료 아님, 건조 안 됨, 노출 한도, 프로젝트·호기 다름 …)은 서버가 판정하고 이 화면은 사유를 그대로 보인다.
// 열린 실적이 없어도 저장할 수 있다(자재 기록이다). 기능 권한은 서버가 막고, 버튼은 작업자의 기능 목록에 있을 때만 켠다.
import { useCallback, useEffect, useMemo, useState } from "react";
import { BigButton } from "../BigButton";
import { TextKeys } from "../Keypad";
import { Modal } from "../Modal";
import { usePop } from "../context";
import type { PopDialogProps } from "../panels";
import {
  errMsg, getIssues, getOptions, getTag, postDry, postIssue, postReturn, postScrap,
  type ConsIssue, type ConsTag, type ConsWelder, type ConsWo,
} from "./consApi";
import { NumPad } from "./NumPad";

type Tab = "issue" | "return" | "crew" | "dry";
type TextField = "scan" | "container" | "remark" | "oven" | "gauge";
type NumField = "qty" | "ret" | "scrap" | "temp" | "hours";

const hhmm = (iso: string | null) => (iso ? iso.slice(11, 16) : "");
const left = (min: number | null) => (min === null ? "" : min <= 0 ? "한도 지남" : `${Math.floor(min / 60)}시간 ${min % 60}분`);

export function ConsDialog({ ctx, onClose }: PopDialogProps) {
  const { worker } = usePop();
  const canIssue = worker.funcs.includes("WD.CONS.ISSUE");
  const canDry = worker.funcs.includes("WD.CONS.DRY");
  const defaultWo = Number((ctx?.wo as { wo_seq?: number } | undefined)?.wo_seq ?? ctx?.wo_seq ?? 0) || null;

  const [tab, setTab] = useState<Tab>("issue");
  const [tag, setTag] = useState<ConsTag | null>(null);
  const [welders, setWelders] = useState<ConsWelder[]>([]);
  const [wos, setWos] = useState<ConsWo[]>([]);
  const [welder, setWelder] = useState<number | null>(null);
  const [wo, setWo] = useState<number | null>(defaultWo);
  const [open, setOpen] = useState<ConsIssue[]>([]);
  const [today, setToday] = useState<ConsIssue[]>([]);
  const [sel, setSel] = useState<number | null>(null);
  const [texts, setTexts] = useState<Record<TextField, string>>({ scan: "", container: "", remark: "", oven: "", gauge: "" });
  const [nums, setNums] = useState<Record<NumField, string>>({ qty: "", ret: "", scrap: "", temp: "", hours: "" });
  const [tField, setTField] = useState<TextField>("scan");
  const [nField, setNField] = useState<NumField>("qty");
  const [redry, setRedry] = useState(true);
  const [act, setAct] = useState<string>("건조");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const setText = (f: TextField, v: string) => setTexts((t) => ({ ...t, [f]: v }));
  const setNum = (f: NumField, v: string) => setNums((n) => ({ ...n, [f]: v }));

  const reload = useCallback(async () => {
    try {
      const [o, a, b] = await Promise.all([getOptions(), getIssues(true), getIssues(false)]);
      setWelders(o.welders); setWos(o.work_orders); setOpen(a); setToday(b);
      setWo((cur) => cur ?? (o.work_orders.length === 1 ? o.work_orders[0].wo_seq : null));
    } catch (e) { setErr(errMsg(e, "목록을 받지 못했습니다.")); }
  }, []);
  useEffect(() => { void reload(); }, [reload]);

  const issue = useMemo(() => open.find((i) => i.issue_seq === sel) ?? null, [open, sel]);

  const run = async (fn: () => Promise<string>) => {
    setBusy(true); setErr(""); setMsg("");
    try { setMsg(await fn()); await reload(); }
    catch (e) { setErr(errMsg(e)); }
    finally { setBusy(false); }
  };

  const doScan = async () => {
    const code = texts.scan.trim();
    if (!code) return;
    setErr(""); setMsg("");
    try { setTag(await getTag(code)); setText("scan", ""); setNum("qty", ""); }
    catch (e) { setTag(null); setErr(errMsg(e, "읽은 코드를 찾지 못했습니다.")); }
  };

  const doIssue = () => tag && welder && wo && run(async () => {
    const r = await postIssue({ tag_seq: tag.tag_seq, worker_seq: welder, wo_seq: wo, qty: nums.qty, container_no: texts.container || undefined });
    setTag(await getTag(tag.tag_no)); setNum("qty", ""); setText("container", "");
    return r.message;
  });

  const doReturn = () => issue && run(async () => {
    const r = await postReturn(issue.issue_seq, { qty_returned: nums.ret || "0", qty_scrapped: nums.scrap || undefined, redry_needed: issue.dry_required ? redry : undefined, remark: texts.remark || undefined });
    setSel(null); setNum("ret", ""); setNum("scrap", ""); setText("remark", "");
    return r.message;
  });

  const doScrap = () => issue && run(async () => {
    const r = await postScrap(issue.issue_seq, { qty_scrapped: nums.scrap || undefined, reason: texts.remark });
    setSel(null); setNum("ret", ""); setNum("scrap", ""); setText("remark", "");
    return r.message;
  });

  const doDry = () => tag && run(async () => {
    const r = await postDry({ tag_seq: tag.tag_seq, act_kind: act, oven_no: texts.oven, temp_c: nums.temp, hours: act === "건조" ? nums.hours : undefined, oven_gauge_no: texts.gauge || undefined });
    setTag(r.tag); setNum("temp", ""); setNum("hours", "");
    return r.message;
  });

  const th = "px-2 py-2 text-left text-base font-semibold text-slate-600";
  const td = "px-2 py-2 align-top";
  const tabBtn = (t: Tab, label: string) => <BigButton tone={tab === t ? "primary" : "neutral"} onClick={() => { setTab(t); setErr(""); setMsg(""); }}>{label}</BigButton>;
  const field = (f: TextField, label: string, wide = "w-64") => (
    <label className="block">
      <span className="text-base font-semibold text-slate-600">{label}</span>
      <input
        value={texts[f]}
        onFocus={() => setTField(f)}
        onChange={(e) => setText(f, e.target.value.toUpperCase())}
        onKeyDown={(e) => { if (f === "scan" && e.key === "Enter") void doScan(); }}
        className={`mt-1 block h-14 ${wide} rounded-lg border-2 px-3 text-xl ${tField === f ? "border-sky-600" : "border-slate-400"}`}
      />
    </label>
  );
  const numBox = (f: NumField, label: string, unit = "") => (
    <button type="button" onClick={() => setNField(f)} className={`flex h-14 w-48 items-center justify-between rounded-lg border-2 px-3 text-2xl ${nField === f ? "border-sky-600 bg-sky-50" : "border-slate-300 bg-white"}`}>
      <span className="text-base text-slate-500">{label}</span><span>{nums[f] || "0"} {unit}</span>
    </button>
  );
  const keys = (
    <div className="mt-3 flex flex-wrap items-start gap-4">
      <NumPad value={nums[nField]} onChange={(v) => setNum(nField, v)} />
      <TextKeys value={texts[tField]} onChange={(v) => setText(tField, v)} maxLength={40} />
    </div>
  );
  const tagCard = tag && (
    <div className="mb-3 rounded-lg border border-slate-300 bg-slate-50 p-3 text-lg">
      <div><b>{tag.item_name}</b> · {tag.aws_class} Ø{tag.dia_mm} · 식별표 {tag.tag_no} ({tag.status_name})</div>
      <div>LotNo {tag.lot_no} · 제조 Lot {tag.heat_no ?? "-"} · {tag.pjt_no ?? "-"} {tag.unit_no ?? ""}</div>
      <div>건조 상태 <b>{tag.dry_text}</b> · 불출 가능 <b>{tag.avail_qty} {tag.unit_cd}</b>{tag.exposure_hours && ` · 노출 한도 ${tag.exposure_hours}시간`}</div>
      {!tag.ok && <div role="alert" className="mt-1 font-semibold text-red-700">불출할 수 없습니다: {tag.reasons.join(" / ")}</div>}
    </div>
  );

  return (
    <Modal title="용접재료 불출·반납" wide footer={<BigButton onClick={onClose}>닫기</BigButton>}>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        {tabBtn("issue", "불출")}{tabBtn("return", `반납 (${open.length})`)}{tabBtn("crew", "이 작업반")}{tabBtn("dry", "건조")}
      </div>
      {msg && <div role="status" className="mb-2 rounded bg-emerald-50 px-3 py-2 text-emerald-800">{msg}</div>}
      {err && <div role="alert" className="mb-2 rounded bg-red-50 px-3 py-2 text-red-700">{err}</div>}

      {(tab === "issue" || tab === "dry") && (
        <div className="mb-3 flex items-end gap-2">
          {field("scan", "식별표 QR (스캐너가 읽으면 여기에 들어옵니다)", "w-80")}
          <BigButton disabled={!texts.scan.trim()} onClick={() => void doScan()}>읽기</BigButton>
        </div>
      )}

      {tab === "issue" && (
        <>
          {tagCard}
          <div className="mb-2 text-base font-semibold text-slate-600">받는 용접사 (이 작업반 명단)</div>
          <div className="mb-3 flex flex-wrap gap-2">
            {welders.map((w) => <BigButton key={w.worker_seq} tone={welder === w.worker_seq ? "primary" : "neutral"} onClick={() => setWelder(w.worker_seq)}>{w.stamp_no} {w.worker_name}</BigButton>)}
            {welders.length === 0 && <span className="text-slate-500">등록된 용접사가 없습니다.</span>}
          </div>
          <div className="mb-2 text-base font-semibold text-slate-600">작업지시 (이 작업반의 배분·진행)</div>
          <div className="mb-3 flex flex-wrap gap-2">
            {wos.map((w) => <BigButton key={w.wo_seq} tone={wo === w.wo_seq ? "primary" : "neutral"} onClick={() => setWo(w.wo_seq)}>{w.erp_wo_no} {w.item_name ?? ""} {w.unit_no ?? ""}</BigButton>)}
            {wos.length === 0 && <span className="text-slate-500">배분·진행 중인 작업지시가 없습니다.</span>}
          </div>
          <div className="flex flex-wrap items-end gap-3">
            {numBox("qty", "수량", tag?.unit_cd ?? "")}
            {tag?.dry_required && <button type="button" onClick={() => setTField("container")} className="contents">{field("container", "휴대 건조통 번호★", "w-48")}</button>}
            {tag && <BigButton tone="ghost" onClick={() => { setNum("qty", tag.avail_qty); setNField("qty"); }}>가능 수량 전부</BigButton>}
            <BigButton tone="primary" disabled={busy || !canIssue || !tag?.ok || !welder || !wo || !(Number(nums.qty) > 0) || (!!tag?.dry_required && !texts.container.trim())} onClick={() => void doIssue()}>불출 저장</BigButton>
          </div>
          {!canIssue && <div className="mt-2 text-base text-slate-600">불출은 반장·용접관리만 할 수 있습니다.</div>}
          {keys}
        </>
      )}

      {tab === "return" && (
        <>
          <div className="max-h-[32vh] overflow-auto rounded border border-slate-300">
            <table className="w-full text-lg">
              <thead className="sticky top-0 bg-slate-100"><tr><th className={th}>용접사</th><th className={th}>재료</th><th className={th}>Lot</th><th className={th}>불출</th><th className={th}>수량</th><th className={th}>한도</th><th className={th}>상태</th></tr></thead>
              <tbody>
                {open.map((i) => (
                  <tr key={i.issue_seq} onClick={() => { setSel(i.issue_seq); setNum("ret", i.qty_issued); setNField("ret"); setRedry(true); }} className={`cursor-pointer border-t border-slate-200 ${i.issue_seq === sel ? "bg-sky-100" : "active:bg-slate-100"}`}>
                    <td className={td}>{i.stamp_no} {i.worker_name}</td><td className={td}>{i.aws_class}</td><td className={td}>{i.lot_no}</td>
                    <td className={td}>{hhmm(i.issued_at)}</td><td className={`${td} text-right`}>{i.qty_issued} {i.unit_cd}</td>
                    <td className={`${td} ${i.status_name === "한도초과" ? "font-bold text-red-700" : ""}`}>{hhmm(i.limit_at)} {left(i.limit_min)}</td>
                    <td className={td}>{i.status_name}</td>
                  </tr>
                ))}
                {open.length === 0 && <tr><td colSpan={7} className="px-3 py-6 text-center text-slate-400">반납할 불출이 없습니다.</td></tr>}
              </tbody>
            </table>
          </div>
          {issue && (
            <div className="mt-3 flex flex-wrap items-end gap-3">
              {numBox("ret", "반납 수량", issue.unit_cd)}{numBox("scrap", "폐기 수량", issue.unit_cd)}
              {issue.dry_required && (
                <label className="flex h-14 items-center gap-2 text-xl"><input type="checkbox" className="h-7 w-7" checked={redry || issue.status_name === "한도초과"} disabled={issue.status_name === "한도초과"} onChange={(e) => setRedry(e.target.checked)} />재건조 필요</label>
              )}
              <button type="button" onClick={() => setTField("remark")} className="contents">{field("remark", "메모 (폐기 사유)", "w-64")}</button>
              <BigButton tone="primary" disabled={busy || !canIssue} onClick={() => void doReturn()}>반납 저장</BigButton>
              <BigButton tone="danger" disabled={busy || !canIssue || !texts.remark.trim()} onClick={() => void doScrap()}>폐기</BigButton>
            </div>
          )}
          {issue && issue.status_name === "한도초과" && <div className="mt-2 text-base text-red-700">노출 한도를 넘은 재료는 반납(재건조 필요)하거나 폐기해야 합니다. 폐기는 메모에 사유를 넣으세요.</div>}
          {issue && keys}
        </>
      )}

      {tab === "crew" && (
        <div className="max-h-[55vh] overflow-auto rounded border border-slate-300">
          <table className="w-full text-lg">
            <thead className="sticky top-0 bg-slate-100"><tr><th className={th}>불출</th><th className={th}>용접사</th><th className={th}>재료·식별표</th><th className={th}>작업지시</th><th className={th}>수량</th><th className={th}>상태</th><th className={th}>한도까지</th></tr></thead>
            <tbody>
              {today.map((i) => (
                <tr key={i.issue_seq} className="border-t border-slate-200">
                  <td className={td}>{hhmm(i.issued_at)}{i.self_issue && <span className="ml-1 rounded bg-amber-500 px-1 text-sm text-white">본인</span>}</td>
                  <td className={td}>{i.stamp_no} {i.worker_name}</td><td className={td}>{i.aws_class} {i.tag_no}</td><td className={td}>{i.erp_wo_no}</td>
                  <td className={`${td} text-right`}>{i.qty_issued} {i.unit_cd}{i.status_name !== "사용중" && i.status_name !== "한도초과" && <div className="text-sm text-slate-500">반납 {i.qty_returned} · 폐기 {i.qty_scrapped}</div>}</td>
                  <td className={`${td} ${i.status_name === "한도초과" ? "font-bold text-red-700" : ""}`}>{i.status_name}</td><td className={td}>{left(i.limit_min)}</td>
                </tr>
              ))}
              {today.length === 0 && <tr><td colSpan={7} className="px-3 py-6 text-center text-slate-400">오늘 불출이 없습니다.</td></tr>}
            </tbody>
          </table>
        </div>
      )}

      {tab === "dry" && (
        <>
          {tag && <div className="mb-3 rounded-lg border border-slate-300 bg-slate-50 p-3 text-lg"><b>{tag.item_name}</b> {tag.aws_class} · {tag.tag_no} · 건조 상태 <b>{tag.dry_text}</b>{!tag.dry_required && <span className="ml-2 text-red-700">건조가 필요한 재료가 아닙니다.</span>}</div>}
          <div className="mb-3 flex flex-wrap items-end gap-2">
            {["건조", "보관투입", "꺼냄"].map((a) => <BigButton key={a} tone={act === a ? "primary" : "neutral"} onClick={() => setAct(a)}>{a === "보관투입" ? "보관 투입" : a}</BigButton>)}
            {field("oven", "오븐 번호★", "w-40")}{field("gauge", "오븐 온도계 번호", "w-48")}
            {numBox("temp", "온도", "°C")}
            {act === "건조" && numBox("hours", "건조 시간", "h")}
            <BigButton tone="primary" disabled={busy || !canDry || !tag || !tag.dry_required || !texts.oven.trim() || !(Number(nums.temp) > 0) || (act === "건조" && !(Number(nums.hours) > 0))} onClick={() => void doDry()}>기록 저장</BigButton>
          </div>
          {!canDry && <div className="mb-2 text-base text-slate-600">건조 기록 권한이 없습니다.</div>}
          {act === "건조" && <div className="mb-2 text-base text-slate-600">지금까지 건조한 시간을 넣으면 끝 시각이 지금, 시작 시각이 그만큼 전으로 기록됩니다.</div>}
          {keys}
        </>
      )}
    </Modal>
  );
}
