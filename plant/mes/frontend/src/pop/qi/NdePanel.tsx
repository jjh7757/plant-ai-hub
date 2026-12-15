// P05-04 비파괴검사 패널 QI_NDE (05 5.4절) — ⑥ 작업조건 자리, 공정 P70.
//  머리 줄(판정 n/N · 불합격 · 재검사 대기) · 버튼([검사기준서] [검사 묶음 새로] [촬영 기록] [이음 판독] [묶음 확정] [부적합 발행]) ·
//  검사 묶음 목록 · 고른 묶음의 조건과 이음 목록(이음을 눌러 고르면 판독·부적합 발행의 대상) · 검사 대상 이음 · 패널 state(messages·progress).
// 틀이 메인을 다시 읽어 `state`가 바뀌면(창에서 처리한 뒤·30초 타이머 포함) 패널도 자기 GET을 다시 부른다(PointPanel과 같은 방식).
// 판정(막는 조건)은 서버가 하고 이 화면은 서버의 문구를 그대로 보인다.
import { useCallback, useEffect, useRef, useState } from "react";
import { BigButton } from "../BigButton";
import { usePop } from "../context";
import type { PopPanelProps } from "../panels";
import { reloadMain, useMainPoll, usePpMain } from "../pp/ppStore";
import { ErrorLine, InfoLine, Td, Th } from "../pp/ui";
import { confirmBatch, getNde, type NdeJointRow, type NdeView } from "./inspApi";
import { aiCellText, countsText, jointKey, ndeButtons, ndeHeadText, progressText, revText, sortNdeJoints, stateLines, warnLines, type NdeSort } from "./inspLogic";
import { NewBatchDialog, ShotDialog } from "./NdeDialogs";
import { ncrTargetsText, tryOpenNcr } from "./ncr";
import { mdhm } from "./logic";
import { errMsg } from "./qiApi";

/** 고른 묶음·이음을 작업지시별로 기억한다 — 메인이 다시 그려져 패널이 새로 만들어져도 남는다 */
const batchByWo = new Map<number, number>();
const jointsByWo = new Map<number, string[]>();
/** 이음 목록 정렬(작업지시별로 기억): 기본은 이음번호, [선판독 순]은 AI 흔적 있는 것부터(AI 09 5.2절) */
const sortByWo = new Map<number, NdeSort>();

export function NdePanel({ wo, state: frameState }: PopPanelProps) {
  const { worker, openDialog } = usePop();
  const main = usePpMain();
  const woSeq = wo?.wo_seq ?? null;
  const [v, setV] = useState<NdeView | null>(null);
  const [batchSel, setBatchSel] = useState<number | null>(woSeq ? batchByWo.get(woSeq) ?? null : null);
  const [sel, setSel] = useState<string[]>(woSeq ? jointsByWo.get(woSeq) ?? [] : []);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [warns, setWarns] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [sortBy, setSortBy] = useState<NdeSort>(woSeq ? sortByWo.get(woSeq) ?? "number" : "number");
  const [newOpen, setNewOpen] = useState(false);
  const [shotOpen, setShotOpen] = useState(false);
  const woRef = useRef(woSeq);
  const mainPoll = useMainPoll();

  const joints = sortNdeJoints(v?.batch?.joints ?? [], sortBy);
  const hasAi = joints.some((j) => !!j.ai_text);
  const selJointSeqs = Array.from(new Set(joints.filter((j) => sel.includes(jointKey(j))).map((j) => j.joint_seq)));

  const load = useCallback(async (poll = false) => {
    if (!woSeq) return;
    try { setV(await getNde(woSeq, batchSel, selJointSeqs, poll)); setErr(""); } catch (e) { setErr(errMsg(e, "비파괴검사 정보를 받지 못했습니다.")); }
  }, [woSeq, batchSel, selJointSeqs.join(",")]);  // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (woRef.current !== woSeq) { woRef.current = woSeq; setBatchSel(woSeq ? batchByWo.get(woSeq) ?? null : null); setSel(woSeq ? jointsByWo.get(woSeq) ?? [] : []); setV(null); }
  }, [woSeq]);
  useEffect(() => { void load(mainPoll()); }, [load, frameState]);  // eslint-disable-line react-hooks/exhaustive-deps

  const pickBatch = (id: number) => { if (woSeq) batchByWo.set(woSeq, id); setBatchSel(id); setSel([]); if (woSeq) jointsByWo.delete(woSeq); };
  const toggleSort = () => { const n: NdeSort = sortBy === "ai" ? "number" : "ai"; if (woSeq) sortByWo.set(woSeq, n); setSortBy(n); };
  const toggleJoint = (j: NdeJointRow) => {
    const k = jointKey(j);
    setSel((cur) => { const n = cur.includes(k) ? cur.filter((x) => x !== k) : [...cur, k]; if (woSeq) jointsByWo.set(woSeq, n); return n; });
  };

  if (!woSeq) return <div className="text-slate-400">작업지시를 고르세요.</div>;
  if (!v) return <div className="text-slate-400">{err || "불러오는 중…"}</div>;

  const st = (frameState as unknown as NdeView["state"] | null) ?? v.state;
  const b = v.batch;
  const btn = ndeButtons(v.buttons, worker.funcs, b);
  const lines = stateLines(st);
  const draft = b && b.head.status_name !== "확정" && b.head.status_name !== "취소";

  const openStd = () => {
    const d = v.std_docs[0];
    openDialog("P01-04", {
      item: (wo as { item_no?: string } | undefined)?.item_no ?? undefined, proc: v.head.proc_cd ?? undefined, wc: main?.crew?.wc_cd ?? undefined, kind: "검사기준서",
      ctx: v.head.erp_wo_no, rev_seq: d?.rev_seq,
    });
  };
  const openRead = () => {
    if (!b) return;
    const unread = (j: NdeJointRow) => !j.judge_name || j.judge_name === "미판독";
    const pick = joints.find((j) => sel.includes(jointKey(j))) ?? joints.find(unread) ?? joints[0];
    if (!pick) return;
    openDialog("P05-05", { wo_seq: woSeq, batch: b.head.insp_seq, joint_seq: pick.joint_seq, repair_rev: pick.repair_rev, proc_cd: v.head.proc_cd });
  };
  const confirm = async () => {
    if (!b || busy) return;
    setBusy(true); setErr(""); setInfo(""); setWarns([]);
    try {
      const r = await confirmBatch(b.head.insp_seq);
      setWarns(warnLines(r.warnings));
      setInfo(`묶음을 확정했습니다. ${r.insp_no ?? ""} ${r.judge_name ?? ""}`);
      await reloadMain();
      if (r.open_ncr && !tryOpenNcr(openDialog, r.open_ncr)) setErr(`불합격 이음 ${ncrTargetsText(r.open_ncr)} — 부적합 발행 창(P05-07)이 아직 연결되지 않아 열지 못했습니다.`);
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };
  const openNcr = () => {
    if (!v.ncr_ctx) return;
    if (!tryOpenNcr(openDialog, v.ncr_ctx)) setErr(`부적합 발행 대상 ${ncrTargetsText(v.ncr_ctx)} — 부적합 발행 창(P05-07)이 아직 연결되지 않았습니다.`);
  };
  const after = async (nb: { head: { insp_seq: number }; warnings?: string[] }, msg: string) => {
    if (woSeq) batchByWo.set(woSeq, nb.head.insp_seq);
    setBatchSel(nb.head.insp_seq); setWarns(warnLines(nb.warnings)); setInfo(msg); setNewOpen(false); setShotOpen(false);
    await reloadMain();
  };
  const reasons = [btn.new_batch, btn.shoot, btn.read, btn.confirm, btn.ncr].filter((x) => x.show && !x.enabled && x.reason).map((x) => x.reason).filter((r, i, a) => a.indexOf(r) === i);

  return (
    <div className="space-y-3 text-base">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-lg font-semibold">
        <span>비파괴검사 · {v.head.erp_wo_no} {v.head.proc_cd ?? ""}</span>
        <span>대상 {v.head.joint_range}</span>
        <span className={v.head.fail_cnt > 0 || v.head.retest_wait > 0 ? "text-amber-800" : "text-sky-800"}>{ndeHeadText(v.head)}</span>
        {st.progress && <span className="text-sky-800">{progressText(st.progress)}</span>}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {btn.std_doc.show && <BigButton disabled={!btn.std_doc.enabled} onClick={openStd}>검사기준서</BigButton>}
        {btn.new_batch.show && <BigButton disabled={!btn.new_batch.enabled || busy} onClick={() => setNewOpen(true)}>검사 묶음 새로</BigButton>}
        {btn.shoot.show && <BigButton disabled={!btn.shoot.enabled || busy} onClick={() => setShotOpen(true)}>촬영 기록</BigButton>}
        {btn.read.show && <BigButton tone="primary" disabled={!btn.read.enabled || busy} onClick={openRead}>이음 판독</BigButton>}
        {btn.confirm.show && <BigButton tone="primary" disabled={!btn.confirm.enabled || busy} onClick={() => void confirm()}>묶음 확정</BigButton>}
        {btn.ncr.show && <BigButton tone="danger" disabled={!btn.ncr.enabled || busy} onClick={openNcr}>부적합 발행</BigButton>}
      </div>
      {reasons.map((r) => <div key={r} className="text-sm text-slate-500">{r}</div>)}
      <ErrorLine msg={err} /><InfoLine msg={info} />
      {warns.map((w) => <div key={w} role="status" className="rounded bg-amber-50 px-3 py-1 font-semibold text-amber-800">{w}</div>)}
      {lines.map((m) => <div key={m} className="font-semibold text-red-700">{m}</div>)}

      <section>
        <div className="mb-1 text-lg font-semibold">검사 묶음</div>
        {v.batches.length === 0 ? <div className="text-slate-500">이 작업지시의 검사 묶음이 없습니다.</div> : (
          <div className="max-h-36 overflow-y-auto">
            <table className="w-full border-collapse text-left">
              <thead><tr><Th>번호</Th><Th>방법 · 범위</Th><Th>상태</Th><Th>판독자</Th></tr></thead>
              <tbody>
                {v.batches.map((x) => (
                  <tr key={x.insp_seq} onClick={() => pickBatch(x.insp_seq)} className={`cursor-pointer active:bg-sky-100 ${b?.head.insp_seq === x.insp_seq ? "bg-sky-50 font-semibold" : ""}`}>
                    <Td className="whitespace-nowrap">{x.insp_no ?? "작성"}</Td>
                    <Td>{x.method_cd} · {x.joint_range ?? ""} <span className="text-sm text-slate-500">{countsText(x.counts)}</span></Td>
                    <Td className="whitespace-nowrap">{x.status_name}{x.judge_name ? ` · ${x.judge_name}` : ""}</Td>
                    <Td className="whitespace-nowrap">{x.reader_name ? `${x.reader_name} ${x.reader_level_name ?? ""}` : "—"}</Td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {b && (
        <section className="space-y-2 rounded border-2 border-sky-200 p-2">
          <div className="text-base">
            <span className="font-semibold">{b.head.insp_no ?? "작성 중"} · 방법 {b.head.method_cd}</span>
            {b.head.std_text && <> · 절차서 {b.head.std_text}</>}
            {b.head.technique && <> · 기법 {b.head.technique}</>}
            {b.head.gauge_no && <> · 장비 {b.head.gauge_no}<span className={b.head.gauge_valid === false ? "font-semibold text-red-700" : ""}>({b.head.gauge_valid === false ? "무효" : "유효"})</span></>}
            {b.head.media_kind_name && <> · 매체 {b.head.media_kind_name}</>}
            {b.head.extent_pct !== null && b.head.extent_pct !== undefined && <> · 범위 {b.head.extent_pct}%</>}
            {countsText(b.head.counts) && <> · <b>{countsText(b.head.counts)}</b></>}
          </div>
          {hasAi && (
            <div className="flex items-center gap-2 text-sm text-slate-500">
              <span>정렬: {sortBy === "ai" ? "선판독 순(흔적 있는 것부터)" : "이음번호 순"}</span>
              <BigButton className="min-h-10 px-3 text-base" onClick={toggleSort}>{sortBy === "ai" ? "이음번호 순" : "선판독 순"}</BigButton>
            </div>
          )}
          <div className="max-h-56 overflow-y-auto">
            <table className="w-full border-collapse text-left">
              <thead><tr><Th>이음</Th><Th>촬영</Th><Th>판독</Th>{hasAi && <Th className="text-slate-400">선판독(참고)</Th>}</tr></thead>
              <tbody>
                {joints.map((j) => {
                  const on = sel.includes(jointKey(j));
                  const fail = j.judge_name === "불합격";
                  return (
                    <tr key={jointKey(j)} onClick={() => toggleJoint(j)} className={`cursor-pointer ${on ? "bg-sky-100" : fail ? "bg-red-50" : ""}`}>
                      <Td className="whitespace-nowrap font-semibold">{on ? "✔ " : ""}{j.joint_no} {revText(j.repair_rev)}<div className="text-sm font-normal text-slate-500">{j.stage_name ?? ""}</div></Td>
                      <Td>{j.media_no ? <>{j.media_no}{j.media_cnt ? ` · ${j.media_cnt}장` : ""}<div className="text-sm text-slate-500">{mdhm(j.shot_at)} {j.shot_by_name ?? ""}{j.files ? ` · 영상 ${j.files}` : ""}</div></> : <span className="text-slate-400">미촬영</span>}</Td>
                      <Td className={fail ? "font-semibold text-red-700" : ""}>
                        {j.judge_name && j.judge_name !== "미판독" ? <>{j.judge_name}{j.defect_type_name ? ` · ${j.defect_type_name}` : ""}{j.ind_size_mm ? ` ${j.ind_size_mm}mm` : ""}{j.ind_location ? ` ${j.ind_location}` : ""}
                          <div className="text-sm font-normal text-slate-500">{j.read_by_name ?? ""} {mdhm(j.read_at)}</div></> : <span className="text-slate-400">미판독</span>}
                      </Td>
                      {hasAi && <Td className="whitespace-nowrap bg-slate-50 text-sm font-normal text-slate-400">{aiCellText(j)}</Td>}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {draft && <div className="text-sm text-slate-500">이음을 눌러 고르면 [이음 판독]이 그 이음부터 열립니다. 고르지 않으면 판독하지 않은 첫 이음부터 엽니다.</div>}
        </section>
      )}

      <section>
        <div className="mb-1 text-lg font-semibold">검사 대상 이음 ({v.targets.length})</div>
        {v.targets.length === 0 ? <div className="text-slate-500">지금 검사할 이음이 없습니다.</div> : (
          <div className="max-h-36 overflow-y-auto">
            <table className="w-full border-collapse text-left">
              <thead><tr><Th>이음</Th><Th>방법</Th><Th>범위</Th><Th>시점</Th><Th>상태</Th></tr></thead>
              <tbody>
                {v.targets.map((t) => (
                  <tr key={`${jointKey(t)}${t.insp_item_seq}`}>
                    <Td className="whitespace-nowrap">{t.joint_no} {revText(t.repair_rev)}</Td>
                    <Td>{t.insp_item_cd}</Td>
                    <Td>{t.extent_pct ?? ""}{t.extent_pct !== null && t.extent_pct !== undefined ? "%" : ""}</Td>
                    <Td>{t.stage_name ?? ""}</Td>
                    <Td>{t.req_status_name ?? ""}</Td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {newOpen && <NewBatchDialog woSeq={woSeq} methods={v.methods} targets={v.targets} onClose={() => setNewOpen(false)} onDone={(nb) => void after(nb, `검사 묶음을 만들었습니다. ${nb.head.insp_no ?? ""}`)} />}
      {shotOpen && b && <ShotDialog batchSeq={b.head.insp_seq} joints={sel.length ? joints.filter((j) => sel.includes(jointKey(j))) : joints} onClose={() => setShotOpen(false)} onDone={(nb) => void after(nb, "촬영을 기록했습니다.")} />}
    </div>
  );
}
