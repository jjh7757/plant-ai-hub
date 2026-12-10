// P05-06 수압시험 패널 QI_HYDRO (05 5.6절) — ⑥ 작업조건 자리, 공정 P80.
//  머리(작업지시·품명·ITP 수압 활동과 포인트) · 압력 조건(설계압력★·계수·시험 압력·매체★·수온★) · 압력계(QR → 유효·눈금 비율) ·
//  승압 단계·유지·누설 · 입회 · 첨부 · 버튼 [저장] [단계 기록] [유지 시작] [유지 끝] [누설 확인] [기록지 첨부] [입회 기록] [확정].
// 틀이 메인을 다시 읽어 `state`가 바뀌면 패널도 자기 GET을 다시 부른다(PointPanel과 같은 방식). 막는 판정은 서버가 하고 문구를 그대로 보인다.
import { useCallback, useEffect, useRef, useState } from "react";
import { BigButton } from "../BigButton";
import { usePop } from "../context";
import type { PopPanelProps } from "../panels";
import { reloadMain, useMainPoll } from "../pp/ppStore";
import { Choice, ErrorLine, InfoLine, NumField, TextField, Td, Th } from "../pp/ui";
import { GaugeField } from "./GaugeField";
import { attachHydro, confirmHydro, getHydro, saveHold, saveHydro, type HydroRecord, type HydroView } from "./inspApi";
import {
  buildHydroBody, calcTestMpa, gaugeGap, gaugeRatioPct, holdElapsed, hydroButtons, hydroConfirmBlockers, hydroDraftOf, hydroSaveError, maxScaleOf, progressText, ratioWarn,
  stateLines, stepsText, todayOf, warnLines, type HydroDraft,
} from "./inspLogic";
import { HoldEndDialog, LeakDialog, StepDialog } from "./HydroStepDialog";
import { mdhm } from "./logic";
import { errMsg, fileToB64 } from "./qiApi";

type Win = "step" | "hold_end" | "leak" | null;

export function HydroPanel({ wo, state: frameState }: PopPanelProps) {
  const { worker, openDialog } = usePop();
  const woSeq = wo?.wo_seq ?? null;
  const [v, setV] = useState<HydroView | null>(null);
  const [d, setD] = useState<HydroDraft | null>(null);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [warns, setWarns] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [win, setWin] = useState<Win>(null);
  const file = useRef<HTMLInputElement>(null);
  const seenSeq = useRef<number | null | undefined>(undefined);
  const mainPoll = useMainPoll();

  const load = useCallback(async (poll = false) => {
    if (!woSeq) return;
    try { setV(await getHydro(woSeq, poll)); setErr(""); } catch (e) { setErr(errMsg(e, "수압시험 정보를 받지 못했습니다.")); }
  }, [woSeq]);
  useEffect(() => { void load(mainPoll()); }, [load, frameState]);  // eslint-disable-line react-hooks/exhaustive-deps

  // 입력 칸은 기록이 바뀌어 새로 잡힐 때(처음·저장 뒤·다른 작업지시)만 서버 값으로 채운다 — 읽기 때마다 덮어쓰면 입력 중인 값이 사라진다
  const recSeq = v?.record?.head.insp_seq ?? null;
  useEffect(() => {
    if (!v) return;
    if (seenSeq.current === recSeq && d) return;
    seenSeq.current = recSeq;
    setD(hydroDraftOf(v.record, v.defaults));
  }, [v, recSeq]);  // eslint-disable-line react-hooks/exhaustive-deps

  if (!woSeq) return <div className="text-slate-400">작업지시를 고르세요.</div>;
  if (!v || !d) return <div className="text-slate-400">{err || "불러오는 중…"}</div>;

  const st = (frameState as unknown as HydroView["state"] | null) ?? v.state;
  const rec = v.record;
  const h = rec?.head;
  const btn = hydroButtons(v, worker.funcs);
  const calc = calcTestMpa(d.mawp, d.factor);
  const testShown = d.test || calc;
  const testEdited = !!d.test && !!calc && Number(d.test) !== Number(calc);
  const ratio = gaugeRatioPct(testShown, maxScaleOf(rec)) ?? (h?.gauge_ratio_pct !== null && h?.gauge_ratio_pct !== undefined ? Number(h.gauge_ratio_pct) : null);
  const ratioMsg = ratioWarn(ratio, v.defaults.range_min_pct, v.defaults.range_max_pct);
  const saveProblem = hydroSaveError(d, v.defaults.gauge_count);
  const blockers = hydroConfirmBlockers(rec, v.defaults.gauge_count);
  const lines = stateLines(st);
  const elapsed = holdElapsed(h?.hold_from, h?.hold_to, new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 19));
  const noAct = !v.head.act;

  const take = async (r: HydroRecord, msg: string) => {
    setV((cur) => (cur ? { ...cur, record: r } : cur));
    seenSeq.current = r.head.insp_seq; setD(hydroDraftOf(r, v.defaults));
    setWarns(warnLines(r.warnings)); setInfo(msg); setWin(null);
    await reloadMain();
  };
  const run = async (fn: () => Promise<void>) => { setBusy(true); setErr(""); setInfo(""); setWarns([]); try { await fn(); } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); } };

  const save = () => run(async () => {
    if (saveProblem) throw new Error(saveProblem);
    const r = await saveHydro(buildHydroBody(d, { insp_seq: rec?.head.insp_seq, wo_seq: woSeq }));
    await take(r, `저장했습니다. ${r.head.insp_no ?? ""}`);
  });
  const holdStart = () => run(async () => { if (rec) await take(await saveHold(rec.head.insp_seq, { action: "start" }), "유지를 시작했습니다."); });
  const confirm = () => run(async () => {
    if (!rec) return;
    const r = await confirmHydro(rec.head.insp_seq);
    setWarns(warnLines(r.warnings)); setInfo(`확정했습니다. ${r.insp_no ?? ""} ${r.judge_name ?? ""}`);
    await load(); await reloadMain();
  });
  const attach = (list: FileList | null) => run(async () => {
    if (!rec || !list || list.length === 0) return;
    const files = await Promise.all(Array.from(list).map(fileToB64));
    const r = await attachHydro(rec.head.insp_seq, files);
    setInfo(`첨부했습니다. (모두 ${r.count}건)`);
  });

  const set = (p: Partial<HydroDraft>) => setD({ ...d, ...p });
  const act = v.head.act;

  return (
    <div className="space-y-3 text-base">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-lg font-semibold">
        <span>수압시험 · {v.head.erp_wo_no} {v.head.proc_cd ?? ""}</span>
        <span>{v.head.item_name ?? ""}{v.head.unit_no ? ` [${v.head.unit_no}]` : ""}</span>
        {act ? <span>ITP {act.act_name}{act.points.length ? ` (${act.points.map((p) => `${p.insp_party_name} ${p.point_kind_name ?? ""}`).join(" · ")})` : ""}</span> : <span className="rounded bg-red-100 px-2 text-red-700">ITP에 수압 활동이 없습니다</span>}
        {st.progress && <span className="text-sky-800">{progressText(st.progress)}분</span>}
        {h && <span className="text-slate-700">{h.insp_no} {h.status_name}{h.judge_name ? ` · ${h.judge_name}` : ""}</span>}
      </div>
      {act && act.points.length > 0 && (
        <div className="text-sm text-slate-600">{act.points.map((p) => `${p.insp_party_name} ${p.point_kind_name ?? ""} ${p.status_name ?? "미도래"}${p.insp_no ? ` ${p.insp_no}` : ""}`).join(" · ")}</div>
      )}
      <ErrorLine msg={err} /><InfoLine msg={info} />
      {warns.map((w) => <div key={w} role="status" className="rounded bg-amber-50 px-3 py-1 font-semibold text-amber-800">{w}</div>)}
      {lines.map((m) => <div key={m} className="font-semibold text-red-700">{m}</div>)}

      <section className="space-y-2">
        <div className="text-lg font-semibold">압력 조건</div>
        <div className="flex flex-wrap items-center gap-3">
          <NumField label="설계압력(MAWP)★ MPa" value={d.mawp} onChange={(x) => set({ mawp: x, test: "" })} disabled={busy || noAct} />
          <NumField label="계수" value={d.factor} onChange={(x) => set({ factor: x, test: "" })} disabled={busy || noAct} />
          <NumField label="시험 압력 MPa" value={testShown} onChange={(x) => set({ test: x })} disabled={busy || noAct} />
          <NumField label="수온★ °C" value={d.temp} onChange={(x) => set({ temp: x.replace(/\..*/, "") })} disabled={busy || noAct} />
          <Choice label="" items={[{ id: "물", label: "물" }, { id: "기타", label: "기타" }]} value={(d.medium === "물" || d.medium === "기타" ? d.medium : "") as "물" | "기타" | ""} onPick={(x) => set({ medium: x })} />
        </div>
        <div className="text-sm text-slate-500">시험 압력 = 설계압력 × 계수{calc ? ` = ${calc} MPa` : ""}(ITP 활동의 값{act?.hydro_factor ? ` ${act.hydro_factor}` : ""}). 매체★ 물·기타.</div>
        {testEdited && <TextField label="시험 압력을 고친 사유★" value={d.testReason} onChange={(x) => set({ testReason: x })} />}
        <GaugeField label={`압력계★ (${v.defaults.gauge_count}개 이상, QR)`} gauges={d.gauges} onChange={(g) => set({ gauges: g })} date={todayOf()} roleLabel="압력계" disabled={busy || noAct} />
        {rec && rec.gauges.length > 0 && (
          <div className="text-sm text-slate-600">
            {rec.gauges.map((g) => `${g.gauge_no} (${g.range_min ?? 0}~${g.range_max ?? "?"} ${g.unit_name ?? "MPa"})`).join(" · ")}
            {ratio !== null && <> · 눈금 비율 <b className={ratioMsg ? "text-amber-800" : ""}>{ratio}%</b></>}
          </div>
        )}
        {ratioMsg && <div className="font-semibold text-amber-800">{ratioMsg}</div>}
        <div className="flex flex-wrap items-center gap-2">
          {btn.save.show && <BigButton tone="primary" disabled={busy || !btn.save.enabled || !!saveProblem} onClick={() => void save()}>저장</BigButton>}
          {btn.save.show && saveProblem && <span className="text-sm text-slate-500">{saveProblem}</span>}
          {btn.save.show && !btn.save.enabled && btn.save.reason && <span className="text-sm text-slate-500">{btn.save.reason}</span>}
        </div>
      </section>

      <section className="space-y-1">
        <div className="text-lg font-semibold">승압 · 유지 · 누설</div>
        {!rec ? <div className="text-slate-500">조건을 저장하면 단계를 기록할 수 있습니다.</div> : (
          <>
            {rec.steps.length > 0 && (
              <div className="max-h-32 overflow-y-auto">
                <table className="w-full border-collapse text-left">
                  <thead><tr><Th>단계</Th><Th>시각</Th><Th>압력</Th><Th>압력계 1</Th><Th>압력계 2</Th></tr></thead>
                  <tbody>
                    {rec.steps.map((s) => (
                      <tr key={s.step_no}>
                        <Td>{s.step_no}</Td><Td>{mdhm(s.at)}</Td><Td>{s.pressure_mpa}</Td><Td>{s.gauge1_mpa ?? "—"}</Td>
                        <Td>{s.gauge2_mpa ?? "—"}{gaugeGap(s) ? <span className="ml-1 text-sm text-slate-500">차 {gaugeGap(s)}</span> : null}</Td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div>승압 {stepsText(rec.steps) || "—"}</div>
            <div>
              유지 {h?.hold_from ? `시작 ${mdhm(h.hold_from)}` : "시작 전"}{h?.hold_to ? ` · 끝 ${mdhm(h.hold_to)}` : h?.hold_from ? " · 진행 중" : ""}
              {h?.hold_min !== null && h?.hold_min !== undefined ? ` · ${h.hold_min}분` : elapsed !== null ? ` · 경과 ${elapsed}분` : ""}
              {h?.min_hold ? ` (최소 ${h.min_hold}분)` : ""}
              {h?.hold_min !== null && h?.hold_min !== undefined && h.min_hold && h.hold_min < h.min_hold && <span className="ml-1 font-semibold text-red-700">짧음</span>}
              {h?.drop_mpa ? ` · 강하 ${h.drop_mpa} MPa` : ""}
            </div>
            <div className={h?.leak_yn ? "font-semibold text-red-700" : ""}>
              누설 {h?.leak_yn === null || h?.leak_yn === undefined ? "확인 전" : h.leak_yn ? `있음${h.leak_location ? ` — ${h.leak_location}` : ""}` : "없음"}
              {h?.visual_ok !== null && h?.visual_ok !== undefined ? ` · 육안 ${h.visual_ok ? "이상 없음" : "이상 있음"}` : ""}
            </div>
          </>
        )}
        <div className="flex flex-wrap items-center gap-2 pt-1">
          {btn.step.show && <BigButton disabled={busy || !btn.step.enabled || !rec} onClick={() => setWin("step")}>단계 기록</BigButton>}
          {btn.hold_start.show && <BigButton disabled={busy || !btn.hold_start.enabled || !rec} onClick={() => void holdStart()}>유지 시작</BigButton>}
          {btn.hold_end.show && <BigButton disabled={busy || !btn.hold_end.enabled || !rec} onClick={() => setWin("hold_end")}>유지 끝</BigButton>}
          {btn.leak.show && <BigButton disabled={busy || !btn.leak.enabled || !rec} onClick={() => setWin("leak")}>누설 확인</BigButton>}
          {btn.attach.show && <BigButton disabled={busy || !btn.attach.enabled || !rec} onClick={() => file.current?.click()}>기록지 첨부</BigButton>}
          <input ref={file} type="file" accept="image/*,application/pdf" capture="environment" multiple className="hidden" onChange={(e) => { void attach(e.target.files); e.target.value = ""; }} />
          {v.buttons.witness.visible && worker.funcs.includes("QI.WITNESS.PROXY") && (
            <BigButton disabled={busy || !v.buttons.witness.enabled} onClick={() => openDialog("P05-08", { wo_seq: woSeq, act_seq: act?.act_seq })}>입회 기록</BigButton>
          )}
          {btn.confirm.show && <BigButton tone="primary" disabled={busy || !btn.confirm.enabled} onClick={() => void confirm()}>확정</BigButton>}
        </div>
        {btn.confirm.show && !btn.confirm.enabled && blockers.length > 0 && <div className="text-sm text-slate-500">확정하려면: {blockers.join(" · ")}</div>}
        {[btn.step, btn.hold_end].some((b) => b.show && !b.enabled && b.reason) && <div className="text-sm text-slate-500">{btn.step.reason || btn.hold_end.reason}</div>}
      </section>

      <section>
        <div className="mb-1 text-lg font-semibold">입회</div>
        {!rec || rec.witness.length === 0 ? <div className="text-slate-500">입회 기록이 없습니다.</div> : (
          <ul className="space-y-0.5">
            {rec.witness.map((w) => <li key={w.insp_seq}>{w.insp_party_name} {w.witness_kind_name ?? ""} · {w.insp_no ?? ""} · <b>{w.status_name}</b>{w.judge_name ? ` ${w.judge_name}` : ""}{w.insp_date ? ` ${w.insp_date.slice(5, 10)}` : ""}</li>)}
          </ul>
        )}
      </section>

      {win === "step" && rec && <StepDialog inspSeq={rec.head.insp_seq} nextNo={rec.steps.length + 1} onClose={() => setWin(null)} onDone={(r) => void take(r, "단계를 기록했습니다.")} />}
      {win === "hold_end" && rec && <HoldEndDialog inspSeq={rec.head.insp_seq} onClose={() => setWin(null)} onDone={(r) => void take(r, "유지를 끝냈습니다.")} />}
      {win === "leak" && rec && (
        <LeakDialog inspSeq={rec.head.insp_seq} init={{ leak: rec.head.leak_yn ?? null, location: rec.head.leak_location ?? "", visual: rec.head.visual_ok ?? null, drop: rec.head.drop_mpa ?? "" }}
          onClose={() => setWin(null)} onDone={(r) => void take(r, "누설 확인을 기록했습니다.")} />
      )}
    </div>
  );
}
