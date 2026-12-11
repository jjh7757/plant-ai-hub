// P05-03 자주·순회검사 입력 (05 5.3절). 위: 작업지시·공정·검사방식★·검사시점★·열린 실적·검사자 / 용접 요약(P50) /
// 항목 시트(판정방식·기준·범위·측정값(키패드)·항목판정★ — 수치 항목은 범위로 미리 채움, 범위 밖은 빨강) / 계측기(QR → 유효) / [임시 저장] [확정] [닫기].
// ctx: { wo_seq, mode("자주"|"순회"), stage("초물"|"중물"|"종물") } — 품질검사 패널(QI_POINT)의 [자주검사 입력]과 자주·순회 표의 칸이 연다.
// 확정 응답이 불합격이면 `open_ncr`로 부적합 발행 창(P05-07)을 연다(창이 아직 없으면 문구만).
import { useCallback, useEffect, useRef, useState } from "react";
import { serverToday } from "@plant/ui";
import { BigButton } from "../BigButton";
import { usePop } from "../context";
import { Modal } from "../Modal";
import type { PopDialogProps } from "../panels";
import { reloadMain } from "../pp/ppStore";
import { Choice, ErrorLine, InfoLine, NumField, Td, TextField, Th } from "../pp/ui";
import { GaugeField } from "./GaugeField";
import { confirmInsp, getGaugeValid, getSelfForm, saveSelf, type SelfForm } from "./inspApi";
import {
  autoJudge, buildSelfBody, effectiveJudge, EMPTY_ROW, initRows, isNumeric, isRejected, ITEM_JUDGES, outOfRange, rangeText, selfButtons, setRow, warnLines,
  type GaugeEntry, type RowState,
} from "./inspLogic";
import { ncrTargetsText, tryOpenNcr } from "./ncr";
import { errMsg } from "./qiApi";

const STAGES = ["초물", "중물", "종물"] as const;
const MODES = ["자주", "순회"] as const;

export function SelfInspDialog({ ctx, onClose }: PopDialogProps) {
  const { worker, openDialog } = usePop();
  const woSeq = (ctx?.wo_seq as number | undefined) ?? 0;
  const [mode, setMode] = useState<string>((ctx?.mode as string | undefined) ?? "자주");
  const [stage, setStage] = useState<string>((ctx?.stage as string | undefined) ?? "종물");
  const [form, setForm] = useState<SelfForm | null>(null);
  const [rows, setRows] = useState<Record<number, RowState>>({});
  const [gauges, setGauges] = useState<GaugeEntry[]>([]);
  const [remark, setRemark] = useState("");
  const [inspSeq, setInspSeq] = useState<number | null>(null);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [warns, setWarns] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<{ judge: string | null; no: string | null; ncr: string } | null>(null);
  const seq = useRef(0);

  const load = useCallback(async () => {
    if (!woSeq) { setErr("작업지시를 고르지 않았습니다."); return; }
    const my = ++seq.current;
    setForm(null); setErr(""); setInfo(""); setWarns([]); setDone(null);
    try {
      const f = await getSelfForm(woSeq, mode, stage);
      if (my !== seq.current) return;
      setForm(f);
      setRows(initRows(f.items, f.draft));
      setInspSeq(f.draft?.insp_seq ?? null);
      setRemark((f.draft?.remark as string | null | undefined) ?? "");
      const g0: GaugeEntry[] = (f.draft?.gauges ?? []).map((g) => ({ gauge_no: g.gauge_no, use_role: g.use_role ?? undefined, info: null }));
      setGauges(g0);
      // 작성 중 기록의 계측기는 오늘 기준으로 다시 확인한다
      const checked = await Promise.all(g0.map(async (g) => { try { return { ...g, info: await getGaugeValid(g.gauge_no, serverToday()) }; } catch { return g; } }));
      if (my === seq.current) setGauges(checked);
    } catch (e) { if (my === seq.current) setErr(errMsg(e, "검사 입력 정보를 받지 못했습니다.")); }
  }, [woSeq, mode, stage]);
  useEffect(() => { void load(); }, [load]);

  const funcOk = !!form && worker.funcs.includes(form.func_cd);
  const btn = form ? selfButtons({ canSave: form.can_save, blockMessage: form.block_message, busy, items: form.items, rows, gauges, hasFunc: funcOk }) : null;
  const dateKey = serverToday();

  const bodyOf = () => buildSelfBody({ insp_seq: inspSeq, wo_seq: woSeq, mode, stage, items: form!.items, rows, gauges, remark });

  const save = async () => {
    if (!form || !btn?.save.enabled) { setErr(btn?.save.reason ?? ""); return; }
    setBusy(true); setErr(""); setInfo(""); setWarns([]);
    try {
      const r = await saveSelf(bodyOf());
      setInspSeq(r.insp_seq); setWarns(warnLines(r.warnings));
      setInfo(`임시 저장했습니다. ${r.insp_no ?? ""}`);
      await reloadMain();
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const confirm = async () => {
    if (!form || !btn?.confirm.enabled) { setErr(btn?.confirm.reason ?? ""); return; }
    setBusy(true); setErr(""); setInfo(""); setWarns([]);
    try {
      const saved = await saveSelf(bodyOf());
      setInspSeq(saved.insp_seq);
      const r = await confirmInsp(saved.insp_seq);
      setWarns(warnLines([...(saved.warnings ?? []), ...(r.warnings ?? [])]));
      await reloadMain();
      if (isRejected(r.judge_name) && r.open_ncr) {
        if (tryOpenNcr(openDialog, r.open_ncr)) return; // 이 창은 부적합 발행 창으로 바뀐다
        setDone({ judge: r.judge_name, no: r.insp_no, ncr: ncrTargetsText(r.open_ncr) });
      } else {
        setDone({ judge: r.judge_name, no: r.insp_no, ncr: "" });
      }
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const wo = form?.wo;
  return (
    <Modal
      title={`${mode}검사 입력`} wide
      footer={<>
        {btn && !btn.save.enabled && btn.save.reason && !done && <span className="mr-auto self-center text-base text-slate-500">{btn.save.reason}</span>}
        {btn && btn.save.enabled && !btn.confirm.enabled && !done && <span className="mr-auto self-center text-base text-slate-500">{btn.confirm.reason}</span>}
        <BigButton onClick={onClose} disabled={busy}>닫기</BigButton>
        {!done && <BigButton disabled={busy || !btn?.save.enabled} onClick={() => void save()}>임시 저장</BigButton>}
        {!done && <BigButton tone="primary" disabled={busy || !btn?.confirm.enabled} onClick={() => void confirm()}>확정</BigButton>}
      </>}
    >
      <ErrorLine msg={err} /><InfoLine msg={info} />
      {warns.map((w) => <div key={w} role="status" className="mb-2 rounded bg-amber-50 px-3 py-2 text-lg font-semibold text-amber-800">{w}</div>)}
      {done && (
        <div className="mb-3 space-y-2 rounded border-2 border-slate-300 p-3">
          <div className={`text-2xl font-bold ${isRejected(done.judge) ? "text-red-700" : "text-emerald-700"}`}>확정했습니다 — {done.judge ?? ""} {done.no ?? ""}</div>
          {done.ncr && <div className="text-lg font-semibold text-red-700">불합격입니다. 부적합 발행 대상: {done.ncr} — 부적합 발행 창(P05-07)이 아직 연결되지 않아 열지 못했습니다. 관리자호출·부적합관리에서 발행하십시오.</div>}
          {isRejected(done.judge) && !done.ncr && <div className="text-lg font-semibold text-red-700">불합격입니다. 부적합관리에서 발행하십시오.</div>}
        </div>
      )}
      {!form ? <div className="text-slate-400">{err ? "" : "불러오는 중…"}</div> : (
        <div className="space-y-4">
          <section className="space-y-2">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-lg">
              <span className="font-semibold">작업지시 {wo?.erp_wo_no}</span>
              <span>{wo?.proc_cd} {wo?.proc_name}</span>
              <span>검사자 {form.worker.name}</span>
              <span className={form.open_result ? "text-emerald-700" : mode === "자주" ? "font-semibold text-red-700" : "text-slate-500"}>
                {form.open_result ? `열린 실적 ${form.open_result.result_no}${form.open_result.paused ? " (정지 중)" : ""}` : mode === "자주" ? "열린 실적 없음" : "실적 없이 입력"}
              </span>
              {inspSeq && <span className="text-sky-800">작성 중 기록 있음</span>}
            </div>
            {form.block_message && !form.can_save && <div className="rounded bg-red-50 px-3 py-2 text-lg font-semibold text-red-700">{form.block_message}</div>}
            <div className="flex flex-wrap gap-4">
              <Choice label="검사방식★" items={MODES.map((m) => ({ id: m, label: m }))} value={mode as "자주" | "순회"} onPick={(m) => { if (!busy) setMode(m); }} />
              <Choice label="검사시점★" items={STAGES.map((s) => ({ id: s, label: s }))} value={stage as "초물" | "중물" | "종물"} onPick={(s) => { if (!busy) setStage(s); }} />
            </div>
          </section>

          {form.weld_vt && (
            <section className="rounded bg-slate-50 px-3 py-2 text-lg">
              <span className="font-semibold">용접 육안 요약</span> · 이음 {form.weld_vt.total}개 중 육안 합격 {form.weld_vt.pass}개
              {form.weld_vt.fail_joints.length > 0 && <span className="font-semibold text-red-700"> · 불합격 이음 {form.weld_vt.fail_joints.join(", ")}</span>}
            </section>
          )}

          <section>
            <div className="mb-1 text-lg font-semibold">검사 항목</div>
            {form.items.length === 0 ? <div className="text-slate-500">이 공정에 자체 검사 항목이 없습니다.</div> : (
              <table className="w-full border-collapse text-left">
                <thead><tr><Th>검사항목</Th><Th>기준 · 범위</Th><Th>측정값</Th><Th>항목판정★</Th></tr></thead>
                <tbody>
                  {form.items.map((it) => {
                    const r = rows[it.insp_item_seq] ?? EMPTY_ROW;
                    const bad = isNumeric(it) && outOfRange(it, r.value);
                    const j = effectiveJudge(it, r);
                    return (
                      <tr key={it.insp_item_seq} className={bad ? "bg-red-50" : ""}>
                        <Td>
                          <div className="font-semibold">{it.insp_item_name}{it.is_required && <span className="text-red-700"> ★</span>}</div>
                          <div className="text-sm text-slate-500">{it.insp_item_cd}</div>
                        </Td>
                        <Td className="whitespace-nowrap">{rangeText(it)}</Td>
                        <Td>
                          {isNumeric(it) ? (
                            <div className={bad ? "rounded-lg ring-2 ring-red-500" : ""}>
                              <NumField label="값" value={r.value} onChange={(v) => setRows((cur) => setRow(cur, it.insp_item_seq, { value: v, judge: "" }))} disabled={busy} />
                              {bad && <div className="text-sm font-semibold text-red-700">범위 밖</div>}
                            </div>
                          ) : <span className="text-slate-400">—</span>}
                        </Td>
                        <Td>
                          <div className="flex flex-wrap gap-2">
                            {ITEM_JUDGES.map((x) => (
                              <BigButton key={x} className="min-h-12 px-3 text-lg" disabled={busy}
                                tone={j === x ? (x === "불합격" ? "danger" : "primary") : "neutral"}
                                onClick={() => setRows((cur) => setRow(cur, it.insp_item_seq, { judge: x }))}>{x}</BigButton>
                            ))}
                          </div>
                          {isNumeric(it) && !r.judge && autoJudge(it, r.value) && <div className="text-sm text-slate-500">범위로 채움</div>}
                        </Td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </section>

          <GaugeField label="쓴 계측기 (선택)" gauges={gauges} onChange={setGauges} date={dateKey} disabled={busy} />
          <TextField label="비고" value={remark} onChange={setRemark} />
        </div>
      )}
    </Modal>
  );
}
