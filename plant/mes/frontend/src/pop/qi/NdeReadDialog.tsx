// P05-05 이음 판독 (05 5.5절). 위: 이음번호·차수·시점·용접사 스탬프·WPS·이전 차수 결과 / 영상(화면 보기만) /
// 판독결과★(합격·불합격·보류) · 불량유형★(불합격) · 지시 위치 · 크기(mm) · 지시 수 · 메모 / 판독자 자격 / [저장] [다음 이음] [닫기].
// AI 선판독(AI 09 5.3절): 영상 위에 흔적 상자(종류 추정·점수)를 겹쳐 보인다. 처음 여는 영상은 표시를 끈 채로 열고([표시 켜기]로 대조), [표시 끄기]로 숨긴다.
// 상자는 원본 영상 화소 기준이라 비율(%)로 그린다. [확대 보기]는 영상을 크게 연다 — 서버는 열었는지만 기록하고, 어느 영상이 확인 대상인지는 알리지 않는다.
// ctx: { wo_seq, batch(검사 묶음 insp_seq), joint_seq, repair_rev?, proc_cd? } — 비파괴검사 패널(QI_NDE)의 [판독]이 연다.
import { useCallback, useEffect, useRef, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import type { PopDialogProps } from "../panels";
import { reloadMain } from "../pp/ppStore";
import { useDefectTypes } from "../pp/codesStore";
import { DefectDialog, ErrorLine, InfoLine, NumField, TextField } from "../pp/ui";
import { getBatch, getJointView, markAiSeen, saveReads, type AiImage, type JointView, type NdeBatch } from "./inspApi";
import { aiLine, aiShowDefault, buildReadRow, EMPTY_READ, markBoxes, nextUnread, readDraftOf, readError, readerLine, readJudgesFor, revText, type ReadDraft } from "./inspLogic";
import { errMsg } from "./qiApi";

export function NdeReadDialog({ ctx, onClose }: PopDialogProps) {
  const batchSeq = (ctx?.batch as number | undefined) ?? 0;
  const [cur, setCur] = useState<{ joint_seq: number; repair_rev: number | null }>({ joint_seq: (ctx?.joint_seq as number | undefined) ?? 0, repair_rev: (ctx?.repair_rev as number | null | undefined) ?? null });
  const [view, setView] = useState<JointView | null>(null);
  const [batch, setBatch] = useState<NdeBatch | null>(null);
  const [d, setD] = useState<ReadDraft>(EMPTY_READ);
  const [img, setImg] = useState(0);
  const [defectOpen, setDefectOpen] = useState(false);
  const [aiOn, setAiOn] = useState<Record<number, boolean>>({});  // ai_seq → 사용자가 고른 표시 여부(없으면 처음 열기 규칙)
  const [zoomOpen, setZoomOpen] = useState(false);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);
  const seq = useRef(0);
  const proc = (ctx?.proc_cd as string | undefined) ?? null;
  const defects = useDefectTypes(proc);

  const load = useCallback(async (j: { joint_seq: number; repair_rev: number | null }) => {
    if (!batchSeq || !j.joint_seq) { setErr("묶음이나 이음을 고르지 않았습니다."); return; }
    const my = ++seq.current;
    setView(null); setErr(""); setImg(0); setAiOn({}); setZoomOpen(false);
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

  const curAi: AiImage | undefined = view?.ai?.find((a) => a.serl === view.images[img]?.serl);
  const aiShown = curAi ? (aiOn[curAi.ai_seq] ?? aiShowDefault(curAi)) : false;
  const boxes = aiShown ? markBoxes(curAi) : [];
  const pickImage = (i: number) => {
    setImg(i);
    const a = view?.ai?.find((x) => x.serl === view.images[i]?.serl);
    if (a) void markAiSeen(a.ai_seq).catch(() => undefined);  // 다른 영상을 열었다는 기록(첫 영상은 창을 열 때 서버가 이미 적었다)
  };
  const openZoom = () => {
    if (!curAi) { setZoomOpen(true); return; }
    markAiSeen(curAi.ai_seq, true).then(() => setZoomOpen(true)).catch((e) => setErr(errMsg(e, "확대 보기를 열지 못했습니다.")));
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
                  {view.images.map((im, i) => <BigButton key={im.serl} className="min-h-12 text-base" tone={i === img ? "primary" : "neutral"} onClick={() => pickImage(i)}>{im.file_name}</BigButton>)}
                </div>
                {/* 화면 보기만: 서버가 워터마크를 넣은 이미지를 보내고 열람 기록은 서버가 남긴다. 내려받기·인쇄 버튼이 없다 */}
                {/* 상자를 영상에 정확히 겹치려고 틀이 영상 크기를 그대로 따른다(여백 없음) */}
                <div className="relative inline-block max-w-full">
                  <img src={`${view.images[img].url}?ctx=P05-05`} alt={view.images[img].file_name} draggable={false} onContextMenu={(e) => e.preventDefault()}
                    className="block h-auto max-h-80 w-auto max-w-full select-none rounded border border-slate-300" />
                  <AiBoxes boxes={boxes} />
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <BigButton className="min-h-12 text-base" onClick={openZoom}>확대 보기</BigButton>
                  {curAi && curAi.status === "흔적있음" && (
                    <BigButton className="min-h-12 text-base" tone={aiShown ? "primary" : "neutral"} onClick={() => setAiOn({ ...aiOn, [curAi.ai_seq]: !aiShown })}>
                      {aiShown ? "표시 끄기" : "표시 켜기"}
                    </BigButton>
                  )}
                  {curAi && <span className="text-base text-slate-500">{aiShown || curAi.status !== "흔적있음" ? aiLine(curAi) : "AI 선판독 표시가 꺼져 있습니다. 먼저 직접 보고 [표시 켜기]로 대조하십시오."}</span>}
                </div>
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
      {zoomOpen && view && view.images[img] && (
        <div className="fixed inset-0 z-[60] overflow-auto bg-black/90 p-2" role="dialog" aria-label="확대 보기">
          <div className="sticky top-0 z-10 mb-2 flex items-center gap-2"><BigButton onClick={() => setZoomOpen(false)}>확대 닫기</BigButton>
            <span className="text-base text-white">{view.images[img].file_name}</span></div>
          <div className="relative mx-auto" style={{ width: "200%", maxWidth: "none" }}>
            <img src={`${view.images[img].url}?ctx=P05-05`} alt={view.images[img].file_name} draggable={false} onContextMenu={(e) => e.preventDefault()} className="w-full select-none" />
            <AiBoxes boxes={boxes} />
          </div>
        </div>
      )}
      {defectOpen && <DefectDialog value={d.defect_type_cd} proc={proc} onClose={() => setDefectOpen(false)} onDone={(v) => { setD({ ...d, defect_type_cd: v }); setDefectOpen(false); }} />}
    </Modal>
  );
}

/** 영상 위 흔적 상자(비율 배치). 부모가 relative여야 한다 */
function AiBoxes({ boxes }: { boxes: ReturnType<typeof markBoxes> }) {
  if (boxes.length === 0) return null;
  return (
    <div className="pointer-events-none absolute inset-0" aria-label="AI 선판독 흔적 상자">
      {boxes.map((b, i) => (
        <div key={i} className="absolute border-2 border-amber-400" style={{ left: `${b.left}%`, top: `${b.top}%`, width: `${b.width}%`, height: `${b.height}%` }}>
          <span className="absolute -top-5 left-0 whitespace-nowrap rounded bg-amber-400 px-1 text-xs font-semibold text-black">{b.label}</span>
        </div>
      ))}
    </div>
  );
}
