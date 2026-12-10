// P05-05 이음 판독 (05 5.5절). 위: 이음번호·차수·시점·용접사 스탬프·WPS·이전 차수 결과 / 영상(화면 보기만) /
// 판독결과★(합격·불합격·보류) · 불량유형★(불합격) · 지시 위치 · 크기(mm) · 지시 수 · 메모 / 판독자 자격 / [저장] [다음 이음] [닫기].
// ctx: { wo_seq, batch(검사 묶음 insp_seq), joint_seq, repair_rev?, proc_cd? } — 비파괴검사 패널(QI_NDE)의 [판독]이 연다.
import { useCallback, useEffect, useRef, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import type { PopDialogProps } from "../panels";
import { reloadMain } from "../pp/ppStore";
import { useDefectTypes } from "../pp/codesStore";
import { DefectDialog, ErrorLine, InfoLine, NumField, TextField } from "../pp/ui";
import { getBatch, getJointView, saveReads, type JointView, type NdeBatch } from "./inspApi";
import { buildReadRow, EMPTY_READ, nextUnread, readDraftOf, readError, readerLine, readJudgesFor, revText, type ReadDraft } from "./inspLogic";
import { errMsg } from "./qiApi";

export function NdeReadDialog({ ctx, onClose }: PopDialogProps) {
  const batchSeq = (ctx?.batch as number | undefined) ?? 0;
  const [cur, setCur] = useState<{ joint_seq: number; repair_rev: number | null }>({ joint_seq: (ctx?.joint_seq as number | undefined) ?? 0, repair_rev: (ctx?.repair_rev as number | null | undefined) ?? null });
  const [view, setView] = useState<JointView | null>(null);
  const [batch, setBatch] = useState<NdeBatch | null>(null);
  const [d, setD] = useState<ReadDraft>(EMPTY_READ);
  const [img, setImg] = useState(0);
  const [defectOpen, setDefectOpen] = useState(false);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);
  const seq = useRef(0);
  const proc = (ctx?.proc_cd as string | undefined) ?? null;
  const defects = useDefectTypes(proc);

  const load = useCallback(async (j: { joint_seq: number; repair_rev: number | null }) => {
    if (!batchSeq || !j.joint_seq) { setErr("묶음이나 이음을 고르지 않았습니다."); return; }
    const my = ++seq.current;
    setView(null); setErr(""); setImg(0);
    try {
      const [v, b] = await Promise.all([getJointView(j.joint_seq, batchSeq), getBatch(batchSeq)]);
      if (my !== seq.current) return;
      setView(v); setBatch(b); setD(readDraftOf(v.row));
    } catch (e) { if (my === seq.current) setErr(errMsg(e, "이음 정보를 받지 못했습니다.")); }
  }, [batchSeq]);
  useEffect(() => { void load(cur); }, [load, cur]);

  const extent = batch?.head.extent_pct;
  const judges = readJudgesFor(extent);
  const keepSeq = !!view?.row.defect_type_seq;
  const problem = view ? readError(d, keepSeq) : "읽는 중";
  const qualified = view?.reader ? view.reader.ok : true;
  const defectName = d.defect_type_cd ? defects?.find((x) => x.defect_type_cd === d.defect_type_cd)?.defect_type_name ?? d.defect_type_cd : "";

  const save = async (next: boolean) => {
    if (!view || busy) return;
    if (problem) { setErr(problem); return; }
    setBusy(true); setErr(""); setInfo("");
    try {
      const rr = buildReadRow(view.row, d);
      if (d.judge === "불합격" && !rr.defect_type_cd && view.row.defect_type_seq) rr.defect_type_seq = view.row.defect_type_seq;
      const b = await saveReads(batchSeq, [rr]);
      setBatch(b);
      setInfo(`${view.row.joint_no} ${revText(view.row.repair_rev)} 판독을 저장했습니다.`);
      void reloadMain();
      if (next) {
        const n = nextUnread(b.joints, view.row);
        if (n) setCur({ joint_seq: n.joint_seq, repair_rev: n.repair_rev });
        else setInfo(`${view.row.joint_no} 판독을 저장했습니다. 판독하지 않은 이음이 없습니다.`);
      } else await load(cur);
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const row = view?.row;
  const jt = view?.joint as Record<string, unknown> | undefined;
  const welders = (jt?.welders as { repair_rev: number; stamp_no: string; worker_name: string }[] | undefined)?.filter((w) => w.repair_rev === (row?.repair_rev ?? 0)) ?? [];
  const wps = jt?.wps as { wps_no?: string; rev_no?: string } | null | undefined;
  const hasNext = !!view && !!batch && !!nextUnread(batch.joints, view.row);

  return (
    <Modal
      title={`이음 판독${row ? ` — ${row.joint_no} ${revText(row.repair_rev)}` : ""}`} wide
      footer={<>
        <BigButton onClick={onClose} disabled={busy}>닫기</BigButton>
        <BigButton disabled={busy || !view || !!problem || !qualified} onClick={() => void save(false)}>저장</BigButton>
        <BigButton tone="primary" disabled={busy || !view || !!problem || !qualified || !hasNext} onClick={() => void save(true)}>저장 후 다음 이음</BigButton>
      </>}
    >
      <ErrorLine msg={err} /><InfoLine msg={info} />
      {!view || !row ? <div className="text-slate-400">{err ? "" : "불러오는 중…"}</div> : (
        <div className="space-y-4">
          <section className="space-y-1 text-lg">
            <div className="flex flex-wrap gap-x-4 gap-y-1">
              <span className="font-semibold">{view.batch.insp_no ?? "작성 중 묶음"} · {view.batch.method_cd}</span>
              <span>{row.joint_no} {revText(row.repair_rev)}{row.stage_name ? ` · ${row.stage_name}` : ""}</span>
              {(jt?.jt_name as string | undefined) && <span>{jt?.jt_name as string}</span>}
              {wps?.wps_no && <span>WPS {wps.wps_no}{wps.rev_no ? ` Rev.${wps.rev_no}` : ""}</span>}
              {welders.length > 0 && <span>용접사 {welders.map((w) => `${w.stamp_no} ${w.worker_name}`).join(", ")}</span>}
            </div>
            {view.prev.length > 0 && (
              <div className="text-base text-slate-600">앞 차수·다른 묶음: {view.prev.map((p) => `${p.insp_no ?? ""} R${p.repair_rev ?? 0} ${p.judge_name ?? ""}${p.media_no ? ` (${p.media_no})` : ""}`).join(" · ")}</div>
            )}
            <div className={`text-base ${view.reader && !view.reader.ok ? "font-semibold text-red-700" : "text-slate-600"}`}>판독자 {readerLine(view.reader)}</div>
          </section>

          <section>
            <div className="mb-1 text-lg font-semibold">영상 · 필름 {row.media_no ? `(${row.media_no}${row.media_cnt ? ` · ${row.media_cnt}장` : ""})` : ""}</div>
            {view.images.length === 0 ? <div className="text-slate-500">{row.media_no ? "필름 번호만 기록돼 있습니다." : "촬영 기록이 없습니다."}</div> : (
              <div className="space-y-2">
                <div className="flex flex-wrap gap-2">
                  {view.images.map((im, i) => <BigButton key={im.serl} className="min-h-12 text-base" tone={i === img ? "primary" : "neutral"} onClick={() => setImg(i)}>{im.file_name}</BigButton>)}
                </div>
                {/* 화면 보기만: 서버가 워터마크를 넣은 이미지를 보내고 열람 기록은 서버가 남긴다. 내려받기·인쇄 버튼이 없다 */}
                <img src={`${view.images[img].url}?ctx=P05-05`} alt={view.images[img].file_name} draggable={false} onContextMenu={(e) => e.preventDefault()}
                  className="max-h-80 w-full select-none rounded border border-slate-300 object-contain" />
              </div>
            )}
          </section>

          <section className="space-y-3">
            <div>
              <div className="mb-1 text-base font-semibold text-slate-600">판독결과★</div>
              <div className="flex flex-wrap gap-2">
                {judges.map((x) => <BigButton key={x} tone={d.judge === x ? (x === "불합격" ? "danger" : "primary") : "neutral"} disabled={busy} onClick={() => setD({ ...d, judge: x })}>{x}</BigButton>)}
              </div>
            </div>
            {d.judge === "불합격" && (
              <div className="flex flex-wrap items-center gap-3">
                <BigButton disabled={busy} onClick={() => setDefectOpen(true)}>불량유형★ {defectName ? `— ${defectName}` : "고르기"}</BigButton>
              </div>
            )}
            <div className="flex flex-wrap items-end gap-3">
              <TextField className="min-w-64 flex-1" label="지시 위치 (예: 3시 방향, 루트)" value={d.ind_location} onChange={(v) => setD({ ...d, ind_location: v })} />
              <NumField label="크기 mm" value={d.ind_size_mm} onChange={(v) => setD({ ...d, ind_size_mm: v })} />
              <NumField label="지시 수" value={d.ind_cnt} onChange={(v) => setD({ ...d, ind_cnt: v.replace(/\..*/, "") })} />
            </div>
            <TextField label="메모" value={d.note} onChange={(v) => setD({ ...d, note: v })} />
            {problem && view && <div className="text-base text-slate-500">{problem}</div>}
          </section>
        </div>
      )}
      {defectOpen && <DefectDialog value={d.defect_type_cd} proc={proc} onClose={() => setDefectOpen(false)} onDone={(v) => { setD({ ...d, defect_type_cd: v }); setDefectOpen(false); }} />}
    </Modal>
  );
}
