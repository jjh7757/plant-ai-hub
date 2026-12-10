// P04-05 보수 준비 (04 5.5절). 위: 이음번호·보수 차수·부적합번호·재작업지시번호·보수 상태·한도 초과와 승인 / 부적합 요약(05 허락 판정) / 보수 WPS(회색) /
// 결함 제거: 제거 방법★·제거 깊이·제거 확인 방법★(MT·PT·VT)·판정★·확인한 사람★(검사원·반장의 사번 + PIN)·사진 / [저장] [닫기].
// ctx: { wo_seq(재작업지시), joint_seq } — 패널의 [보수 준비] 버튼이 연다. [저장]을 누르면 반장 확인 창(`useForeman`)이 뜨고, 받은 토큰을 요청에 싣는다
// (`func_cd WD.REPAIR.PREP`, `ref repair:{보수}` — 서버가 `foreman_verify`로 다시 확인한다. 확인한 사람 = 제거한 사람이면 서버가 막는다).
import { useEffect, useRef, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import type { PopDialogProps } from "../panels";
import { errCode, errMsg } from "../pp/ppApi";
import { reloadMain } from "../pp/ppStore";
import { Choice, ErrorLine, InfoLine, NumField, useForeman } from "../pp/ui";
import { ctxNum, useWeldScene } from "./useWeldScene";
import { fileToB64, getRepair, postExcavation, type FileB64, type RepairDetail } from "./weldApi";
import { blockLine, buildExcavationBody, excavationError, FN_PREP, mdhm, ncrAllowedText, repairText, type ExcDraft } from "./weldLogic";

const METHODS = ["가우징", "그라인딩", "절단"];
const CHECKS = ["MT", "PT", "VT"];

export function RepairPrepDialog({ ctx, onClose }: PopDialogProps) {
  const woSeq = ctxNum(ctx, "wo_seq");
  const jointSeq = ctxNum(ctx, "joint_seq");
  const { card, loadErr, reload } = useWeldScene(woSeq, jointSeq);
  const repairSeq = ctxNum(ctx, "repair_seq") ?? card?.repair?.repair_seq ?? null;
  const [foreman, foremanNode] = useForeman();

  const [rep, setRep] = useState<RepairDetail | null>(null);
  const [method, setMethod] = useState("");
  const [depth, setDepth] = useState("");
  const [check, setCheck] = useState("");
  const [judge, setJudge] = useState<"" | "합격" | "불합격">("");
  const [files, setFiles] = useState<FileB64[]>([]);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!repairSeq || !woSeq) return;
    getRepair(repairSeq, woSeq).then(setRep).catch((e) => setErr(errMsg(e, "보수 차수를 받지 못했습니다.")));
  }, [repairSeq, woSeq]);

  const methods = rep?.exc_methods?.length ? rep.exc_methods : METHODS;
  const checks = rep?.exc_checks?.length ? rep.exc_checks : CHECKS;
  const draft: ExcDraft = { woSeq: woSeq ?? 0, method, depth, check, judge };
  const problem = excavationError(draft);
  const ncr = ncrAllowedText(rep?.ncr);
  const overBlocked = !!rep?.over_limit && rep.over_approval_name !== "승인";
  const done = rep?.exc_judge_name === "합격" || rep?.prepared === true;
  const canSave = !!rep && !problem && ncr.tone !== "no" && !overBlocked && !done && rep.status_name === "대기";

  const onFiles = async (list: FileList | null) => {
    if (!list) return;
    try { const add = await Promise.all(Array.from(list).map(fileToB64)); setFiles((f) => [...f, ...add]); } catch { setErr("사진을 읽지 못했습니다."); }
    if (file.current) file.current.value = "";
  };

  const save = async () => {
    if (!rep || !woSeq || problem) return;
    setErr(""); setInfo("");
    const token = await foreman(rep.foreman_func || FN_PREP, rep.foreman_ref, "결함 제거 확인 — 확인하는 사람");
    if (!token) { setErr("확인한 사람의 확인 없이는 저장하지 않습니다."); return; }
    setBusy(true);
    try {
      const r = await postExcavation(rep.repair_seq, buildExcavationBody(draft, token, files));
      setRep(r);
      setInfo(r.prepared
        ? `결함 제거 확인 합격 — 이음 ${r.joint_status_name ?? "보수"}, 보수 ${r.status_name}. 이제 보수 패스를 기록할 수 있습니다.`
        : "결함 제거 확인 불합격이 기록됐습니다. 다시 제거한 뒤 저장하십시오.");
      if (!r.prepared) { setMethod(""); setDepth(""); setCheck(""); setJudge(""); setFiles([]); }
      void reloadMain();
      await reload();
    } catch (e) { setErr(blockLine(errCode(e), errMsg(e))); void reloadMain(); }
    finally { setBusy(false); }
  };

  return (
    <Modal
      title="보수 준비" wide
      footer={<><BigButton onClick={onClose}>닫기</BigButton><BigButton tone="primary" disabled={busy || !canSave} onClick={() => void save()}>저장</BigButton></>}
    >
      <div className="space-y-3">
        <ErrorLine msg={loadErr || err} />
        <InfoLine msg={info} />
        {!rep ? <div className="text-slate-400">{loadErr || err || !repairSeq ? (repairSeq ? "" : "이 이음의 열린 보수 차수가 없습니다.") : "불러오는 중…"}</div> : (
          <>
            <div className="flex flex-wrap gap-x-4 text-lg">
              <b>{rep.joint_no}</b><span>보수 {repairText(rep.repair_rev)}</span><span>부적합 {rep.ncr_no ?? "—"}</span><span>재작업지시 {rep.rework_wo_no ?? "—"}</span>
              <span>보수 상태 <b>{rep.status_name}</b></span><span>이음 {rep.joint_status_name}</span>
              {rep.over_limit && <b className={overBlocked ? "text-red-700" : "text-amber-800"}>보수 차수 한도 초과 — 승인 {rep.over_approval_name ?? "대기"}</b>}
            </div>
            {overBlocked && <div role="alert" className="font-semibold text-red-700">보수 차수 한도 초과 — 품질책임자 승인 전에는 보수 준비·패스를 할 수 없습니다.</div>}

            <section className="rounded border border-slate-300 p-3">
              <div className="mb-1 font-semibold">부적합 요약</div>
              <div>{rep.ncr?.defect_text ?? "결함 내용 없음"} · 처리유형 {rep.ncr?.disposition ?? "—"}</div>
              <div>공인검사원 동의 {rep.ncr?.consent_required ? (rep.ncr.consent_at ? `완료 ${mdhm(rep.ncr.consent_at)}` : "대기") : "필요 없음"}</div>
              <div className={ncr.tone === "no" ? "font-semibold text-red-700" : ncr.tone === "ok" ? "text-emerald-700" : "text-amber-800"}>
                {ncr.tone === "ok" ? "보수를 허락함" : ncr.tone === "no" ? "보수를 허락하지 않음" : "허락 판정 없음"}{ncr.text ? ` — ${ncr.text}` : ""}
              </div>
            </section>

            <section className="rounded border border-slate-300 bg-slate-50 p-3 text-slate-600">
              <span className="font-semibold">보수 WPS</span> {rep.wps ? `${rep.wps.wps_no ?? ""} Rev.${rep.wps.rev_no ?? ""} 조합 ${rep.wps.combo_no ?? "—"} · ${rep.wps.filler_class ?? ""}${rep.wps.preheat_min_c != null ? ` · 예열 ≥ ${rep.wps.preheat_min_c}°C` : ""}${rep.wps.interpass_max_c != null ? ` · 층간 ≤ ${rep.wps.interpass_max_c}°C` : ""}` : "정해지지 않음"}
            </section>

            {done ? (
              <section className="rounded border border-emerald-300 bg-emerald-50 p-3 text-lg">
                결함 제거 확인 <b>{rep.exc_judge_name}</b> · {rep.exc_method ?? ""} {rep.exc_depth_mm ? `${rep.exc_depth_mm}mm` : ""} · 확인 {rep.exc_check ?? ""} · {mdhm(rep.exc_at)}
              </section>
            ) : (
              <section className="space-y-3 rounded border border-slate-300 p-3">
                <div className="font-semibold">결함 제거</div>
                <Choice label="제거 방법★" items={methods.map((m) => ({ id: m, label: m }))} value={method} onPick={setMethod} />
                <NumField label="제거 깊이(mm)" value={depth} onChange={setDepth} />
                <Choice label="제거 확인 방법★" items={checks.map((m) => ({ id: m, label: m }))} value={check} onPick={setCheck} />
                <Choice label="판정★" items={[{ id: "합격" as const, label: "합격" }, { id: "불합격" as const, label: "불합격" }]} value={judge} onPick={setJudge} />
                <div className="flex flex-wrap items-center gap-2">
                  <input ref={file} type="file" accept="image/*" capture="environment" multiple className="hidden" onChange={(e) => void onFiles(e.target.files)} />
                  <BigButton onClick={() => file.current?.click()}>사진 찍기·고르기(선택)</BigButton>
                  {files.map((f, i) => <span key={`${f.name}${i}`} className="rounded bg-slate-100 px-2 text-base">{f.name}</span>)}
                  {files.length > 0 && <BigButton tone="ghost" onClick={() => setFiles([])}>사진 지움</BigButton>}
                </div>
                <div className="text-sm text-slate-600">[저장]을 누르면 확인한 사람(검사원 또는 반장)의 사번과 PIN을 묻습니다. 확인한 사람은 제거한 사람(나)과 달라야 합니다. 합격이면 이음이 `보수`, 보수가 `보수중`이 됩니다. 불합격이면 기록만 남고 다시 제거합니다.</div>
                {problem && <div className="text-sm text-slate-500">{problem}</div>}
                {rep.status_name !== "대기" && <div className="text-red-700">보수 상태가 `{rep.status_name}`이라 결함 제거 확인을 저장할 수 없습니다.</div>}
              </section>
            )}
          </>
        )}
      </div>
      {foremanNode}
    </Modal>
  );
}
