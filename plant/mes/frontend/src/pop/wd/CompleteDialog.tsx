// P04-04 용접 완료 (04 5.4절). 위: 이음번호·차수·패스 목록(진행 중은 빨강)·최종층(캡) 패스 유무 / 육안 자주검사: 항목 체크·☐용접사 스탬프 표시·판정★·메모·사진 /
// 결과 미리 보기(저장 뒤) / [완료 저장] [닫기].
// ctx: { wo_seq, joint_seq } — 패널의 [용접 완료] 버튼이 연다. 캡 층 패스가 없으면 확인 창(`no_cap`) 뒤 `confirm_no_cap`을 실어 다시 보낸다.
// 육안 불합격이면 완료로 하지 않고 기록만 남는다(손질 뒤 다시).
import { useRef, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import type { PopDialogProps } from "../panels";
import { errCode, errDetail, errMsg } from "../pp/ppApi";
import { reloadMain } from "../pp/ppStore";
import { Choice, ErrorLine, InfoLine, Td, TextField, Th, useConfirm } from "../pp/ui";
import { ctxNum, useWeldScene } from "./useWeldScene";
import { fileToB64, postComplete, type FileB64, type WeldCompleted } from "./weldApi";
import { VT_ITEMS, blockLine, buildCompleteBody, completeError, hasCapPass, hhmm, openPasses, readConfirm, repairText, type CompleteDraft } from "./weldLogic";

export function CompleteDialog({ ctx, onClose }: PopDialogProps) {
  const woSeq = ctxNum(ctx, "wo_seq");
  const jointSeq = ctxNum(ctx, "joint_seq");
  const { view, card, loadErr, reload } = useWeldScene(woSeq, jointSeq);
  const [confirm, confirmNode] = useConfirm();

  const [checks, setChecks] = useState<string[]>([]);
  const [stamp, setStamp] = useState(false);
  const [judge, setJudge] = useState<"" | "합격" | "불합격">("");
  const [note, setNote] = useState("");
  const [files, setFiles] = useState<FileB64[]>([]);
  const [result, setResult] = useState<WeldCompleted | null>(null);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);

  const passes = card?.passes ?? [];
  const opened = openPasses(card).length > 0;
  const cap = hasCapPass(passes);
  const draft: CompleteDraft = { woSeq: woSeq ?? 0, jointSeq: jointSeq ?? 0, judge, checks, stamp, note };
  const problem = completeError(draft, opened);
  const noResult = !!view && !view.open_result;
  const rework = !!view?.head.is_rework;

  const toggle = (k: string) => setChecks((c) => (c.includes(k) ? c.filter((x) => x !== k) : [...c, k]));
  const onFiles = async (list: FileList | null) => {
    if (!list) return;
    try { const add = await Promise.all(Array.from(list).map(fileToB64)); setFiles((f) => [...f, ...add]); }
    catch { setErr("사진을 읽지 못했습니다."); }
    if (file.current) file.current.value = "";
  };

  const save = async () => {
    if (!woSeq || !jointSeq || problem) return;
    setBusy(true); setErr(""); setInfo("");
    const flags: Record<string, boolean> = {};
    try {
      for (let n = 0; n < 3; n++) {
        try {
          // 용접 기록 키는 서버가 이음·차수로 찾는다(키를 모르면 0)
          const r = await postComplete(card?.weld_seq ?? null, buildCompleteBody(draft, files, flags));
          setResult(r);
          setInfo(r.completed
            ? `${r.joint_no} 용접 완료 저장 — 이음 상태 ${r.joint_status_name}`
            : `${r.joint_no} 육안 ${r.vt_judge_name} — 기록만 남았습니다. 손질한 뒤 다시 [용접 완료]를 하십시오.`);
          void reloadMain();
          await reload();
          return;
        } catch (e) {
          const c = errCode(e) === "confirm_required" ? readConfirm(errDetail(e)) : null;
          if (!c || flags[c.flag]) throw e;
          if (!(await confirm(c.message, c.yes, "취소"))) { setErr("저장하지 않았습니다."); return; }
          flags[c.flag] = true;
        }
      }
    } catch (e) { setErr(blockLine(errCode(e), errMsg(e))); void reloadMain(); }
    finally { setBusy(false); }
  };

  const j = card?.joint;
  return (
    <Modal
      title="용접 완료" wide
      footer={<><BigButton onClick={onClose}>닫기</BigButton><BigButton tone="primary" disabled={busy || !card || !!result?.completed || noResult || !!problem || !card.buttons.complete.enabled} onClick={() => void save()}>완료 저장</BigButton></>}
    >
      <div className="space-y-3">
        <ErrorLine msg={loadErr || err} />
        <InfoLine msg={info} />
        {!card ? <div className="text-slate-400">{loadErr ? "" : "불러오는 중…"}</div> : (
          <>
            <div className="flex flex-wrap items-center gap-x-4 text-lg">
              <b>{j!.joint_no}</b><span>{repairText(card.rev)}</span>
              <span className={cap ? "text-emerald-700" : "text-amber-800"}>최종층(캡) 패스 {cap ? "있음" : "없음"}</span>
              {rework && card.repair && <span>보수 R{card.repair.repair_rev} · {card.repair.ncr_no ?? ""}</span>}
            </div>
            {noResult && <div className="text-red-700">작업을 시작한 뒤에 기록할 수 있습니다.</div>}
            {!card.buttons.complete.enabled && !result?.completed && <div className="text-red-700">{card.buttons.complete.reason}</div>}
            {opened && <div role="alert" className="font-semibold text-red-700">진행 중 패스가 있습니다 — [패스] 창에서 [패스 끝]을 먼저 하십시오.</div>}

            <table className="w-full border-collapse text-left">
              <thead><tr><Th>번호</Th><Th>층</Th><Th>용접사</Th><Th>프로세스</Th><Th>시작~끝</Th><Th>상태</Th></tr></thead>
              <tbody>
                {passes.map((p) => (
                  <tr key={p.pass_seq} className={p.status_name === "진행" ? "bg-red-50 font-semibold text-red-800" : p.status_name === "취소" ? "text-slate-400 line-through" : ""}>
                    <Td>{p.pass_no}</Td><Td>{p.layer_kind_name}</Td><Td>{p.stamp ?? ""}</Td><Td>{p.process ?? ""}</Td><Td className="whitespace-nowrap">{hhmm(p.start_at)}~{p.end_at ? hhmm(p.end_at) : ""}</Td><Td>{p.status_name}</Td>
                  </tr>
                ))}
                {passes.length === 0 && <tr><Td className="text-slate-500">패스 없음</Td></tr>}
              </tbody>
            </table>

            <section className="space-y-2 rounded border border-slate-300 p-3">
              <div className="font-semibold">육안 자주검사</div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                {VT_ITEMS.map((k) => (
                  <label key={k} className="flex items-center gap-2 text-xl"><input type="checkbox" className="h-7 w-7" checked={checks.includes(k)} onChange={() => toggle(k)} />{k}</label>
                ))}
                <label className="flex items-center gap-2 text-xl"><input type="checkbox" className="h-7 w-7" checked={stamp} onChange={(e) => setStamp(e.target.checked)} />용접사 스탬프 표시(이음 옆 각인 또는 표시)</label>
              </div>
              <Choice label="판정★" items={[{ id: "합격" as const, label: "합격" }, { id: "불합격" as const, label: "불합격" }]} value={judge} onPick={setJudge} />
              {judge === "불합격" && <div className="text-sm text-slate-600">육안 불합격이면 완료로 하지 않고 기록만 남습니다(손질 뒤 다시).</div>}
              <TextField label="메모" value={note} onChange={setNote} />
              <div className="flex flex-wrap items-center gap-2">
                <input ref={file} type="file" accept="image/*" capture="environment" multiple className="hidden" onChange={(e) => void onFiles(e.target.files)} />
                <BigButton onClick={() => file.current?.click()}>사진 찍기·고르기(선택)</BigButton>
                {files.map((f, i) => <span key={`${f.name}${i}`} className="rounded bg-slate-100 px-2 text-base">{f.name}</span>)}
                {files.length > 0 && <BigButton tone="ghost" onClick={() => setFiles([])}>사진 지움</BigButton>}
              </div>
            </section>

            {result && (
              <section className="rounded border border-slate-300 bg-slate-50 p-3 text-lg">
                <div className="font-semibold">결과</div>
                <div>이음 상태 <b>{result.joint_status_name}</b>{result.completed ? "" : " (완료로 하지 않음)"}</div>
                {result.completed && (
                  <>
                    <div>남은 검사 요구: {result.nde.length === 0 ? "없음" : result.nde.map((n) => `${n.insp_item_cd ?? ""} ${n.extent_pct ?? ""}% ${n.stage_name ?? ""}`).join(" · ")}</div>
                    <div>PWHT 요구 {result.pwht_req ? "있음" : "없음"}{result.pwht_reset ? " — 이미 끝난 PWHT가 풀려 다시 요구됩니다." : ""}</div>
                  </>
                )}
                {result.warnings.map((w) => <div key={w} className="text-amber-800">{w}</div>)}
              </section>
            )}
            {problem && !opened && <div className="text-sm text-slate-500">{problem}</div>}
          </>
        )}
      </div>
      {confirmNode}
    </Modal>
  );
}
