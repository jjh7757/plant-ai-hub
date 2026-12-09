// P05-02 검사 요청 (05 5.2절). 위: 작업지시·공정·품명, ITP 활동★과 포인트 줄 / 대상: 작업지시 전체·이음·품목 / 희망 일시★·메모·사진 / [요청] [닫기].
// 요청 목록에서 취소(접수 전, 요청자 본인 또는 검사원)와 검사원의 접수·반려(`QI.REQ.ACCEPT`가 있을 때만 보인다).
// ctx(선택): { wo_seq, call_seq, memo } — 패널의 [검사 요청]과 03 품질 호출의 [검사 요청]이 연다. 호출에서 열면 메모 기본값 = 호출 사유.
import { useCallback, useEffect, useRef, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import type { PopDialogProps } from "../panels";
import { usePpMain } from "../pp/ppStore";
import { reloadMain } from "../pp/ppStore";
import { Choice, ErrorLine, InfoLine, Td, TextField, Th } from "../pp/ui";
import { usePop } from "../context";
import {
  NOTICE_SHORT_TEXT, actPointsText, buildRequestBody, canAcceptReq, canCancelReq, canRejectReq, jointText, mdhm, noticeShort, requestError, toLocalInput,
  type ReqDraft,
} from "./logic";
import {
  acceptRequest, cancelRequest, createRequest, errMsg, fileToB64, getReqForm, getRequests, rejectRequest, type FileB64, type JointOpt, type ReqForm, type ReqRow,
} from "./qiApi";

export function RequestDialog({ ctx, onClose }: PopDialogProps) {
  const { worker } = usePop();
  const main = usePpMain();
  const woSeq = (ctx?.wo_seq as number | null | undefined) ?? main?.selected?.wo.wo_seq ?? null;
  const callSeq = (ctx?.call_seq as number | null | undefined) ?? null;
  const memo = (ctx?.memo as string | undefined) ?? "";
  const [form, setForm] = useState<ReqForm | null>(null);
  const [rows, setRows] = useState<ReqRow[]>([]);
  const [actSeq, setActSeq] = useState<number | null>(null);
  const [kind, setKind] = useState("작업지시");
  const [picked, setPicked] = useState<number[]>([]);
  const [wantAt, setWantAt] = useState("");
  const [note, setNote] = useState("");
  const [files, setFiles] = useState<FileB64[]>([]);
  const [reject, setReject] = useState<{ row: ReqRow; reason: string } | null>(null);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [warns, setWarns] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const funcs = worker.funcs;

  const loadRows = useCallback(async () => {
    if (!woSeq) return;
    try { setRows((await getRequests(woSeq)).rows); } catch (e) { setErr(errMsg(e)); }
  }, [woSeq]);

  useEffect(() => {
    if (!woSeq) { setErr("작업지시를 고르지 않았습니다."); return; }
    let alive = true;
    getReqForm(woSeq, callSeq).then((f) => {
      if (!alive) return;
      setForm(f);
      setNote(memo || f.note_default || "");
      if (f.acts[0]) { setActSeq(f.acts[0].act_seq); setWantAt(toLocalInput(f.acts[0].want_at_default)); }
      setWarns(f.warnings);
    }).catch((e) => { if (alive) setErr(errMsg(e)); });
    void loadRows();
    return () => { alive = false; };
  }, [woSeq, callSeq, memo, loadRows]);

  const act = form?.acts.find((a) => a.act_seq === actSeq) ?? null;
  const joints: JointOpt[] = act?.joints ?? [];
  const chosenJoints = joints.filter((j) => picked.includes(j.joint_seq));
  const draft: ReqDraft = { woSeq, act, targetKind: kind, joints: chosenJoints, wantAt, note, callSeq, files };
  const problem = requestError(draft);
  const short = !!act && noticeShort(wantAt, form?.now ?? "", act.lead_h);

  const pickAct = (a: number) => {
    const x = form?.acts.find((v) => v.act_seq === a);
    setActSeq(a); setPicked([]);
    if (x) setWantAt(toLocalInput(x.want_at_default));
  };
  const toggle = (id: number) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));

  const after = async (msg: string) => { setInfo(msg); await loadRows(); void reloadMain(); };
  const run = async (fn: () => Promise<unknown>, msg: string) => {
    setBusy(true); setErr(""); setInfo("");
    try { await fn(); await after(msg); } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const submit = async () => {
    if (problem || busy) { setErr(problem); return; }
    setBusy(true); setErr(""); setInfo(""); setWarns([]);
    try {
      const r = await createRequest(buildRequestBody(draft));
      setWarns(r.warnings);
      setFiles([]); setPicked([]);
      await after(`검사를 요청했습니다. ${r.req_no}`);
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const onFiles = async (list: FileList | null) => {
    if (!list || list.length === 0) return;
    try { const add = await Promise.all(Array.from(list).map(fileToB64)); setFiles((cur) => [...cur, ...add]); } catch { setErr("사진을 읽지 못했습니다."); }
  };

  return (
    <Modal title="검사 요청" wide onClose={onClose}>
      <ErrorLine msg={err} /><InfoLine msg={info} />
      {warns.map((w) => <div key={w} role="status" className="mb-2 rounded bg-amber-50 px-3 py-2 text-lg font-semibold text-amber-800">{w}</div>)}
      {!form ? <div className="text-slate-400">{err ? "" : "불러오는 중…"}</div> : (
        <>
          <section className="mb-4 space-y-3">
            <div className="text-lg text-slate-500">작업지시 {form.wo.erp_wo_no} · {form.wo.proc_cd} {form.wo.proc_name} · {form.wo.item_name ?? ""}</div>
            {callSeq && <div className="text-base text-slate-600">관리자호출(호출 {callSeq})에서 열었습니다.</div>}
            {!form.itp_ok ? <div className="rounded bg-red-50 px-3 py-2 font-semibold text-red-700">ITP 미확정 — 검사를 요청할 수 없습니다.</div> : form.acts.length === 0 ? (
              <div className="text-slate-500">요청할 수 있는 ITP 활동이 없습니다.</div>
            ) : (
              <>
                <div>
                  <div className="mb-1 text-base font-semibold text-slate-600">ITP 활동★ (이 공정과 다음 공정)</div>
                  <div className="flex flex-col gap-2">
                    {form.acts.map((a) => (
                      <BigButton key={a.act_seq} tone={a.act_seq === actSeq ? "primary" : "neutral"} className="text-left" onClick={() => pickAct(a.act_seq)}>
                        {a.sort_no} {a.act_name}{a.next_proc ? " (다음 공정)" : ""} <span className="ml-2 text-base font-normal opacity-80">{actPointsText(a)}</span>
                      </BigButton>
                    ))}
                  </div>
                </div>
                <Choice label="대상 구분" items={form.target_kinds.map((k) => ({ id: k, label: k === "작업지시" ? "작업지시 전체" : k === "품목" ? "품목(생산 Lot)" : k }))} value={kind} onPick={(k) => setKind(k)} />
                {kind === "이음" && (
                  <div>
                    <div className="mb-1 flex items-center gap-3 text-base font-semibold text-slate-600">
                      <span>대상 이음★ — {picked.length}/{joints.length} 고름</span>
                      <BigButton className="min-h-12 text-base" disabled={joints.length === 0} onClick={() => setPicked(picked.length === joints.length ? [] : joints.map((j) => j.joint_seq))}>
                        {picked.length === joints.length && joints.length > 0 ? "모두 해제" : "모두"}
                      </BigButton>
                    </div>
                    {joints.length === 0 ? <div className="text-slate-500">요청할 수 있는 이음이 없습니다(용접이 끝난 이음만 나옵니다).</div> : (
                      <div className="flex max-h-56 flex-wrap gap-2 overflow-y-auto">
                        {joints.map((j) => <BigButton key={j.joint_seq} className="min-h-12 text-lg" tone={picked.includes(j.joint_seq) ? "primary" : "neutral"} onClick={() => toggle(j.joint_seq)}>{jointText(j)}</BigButton>)}
                      </div>
                    )}
                  </div>
                )}
                <label className="block">
                  <span className="mb-1 block text-base font-semibold text-slate-600">희망 일시★</span>
                  <input type="datetime-local" value={wantAt} onChange={(e) => setWantAt(e.target.value)} className="h-14 rounded-lg border-2 border-slate-400 bg-white px-3 text-xl" />
                </label>
                {short && <div className="text-base font-semibold text-amber-700">{NOTICE_SHORT_TEXT}</div>}
                <TextField label="메모" value={note} onChange={setNote} />
                <div className="flex flex-wrap items-center gap-2">
                  <BigButton onClick={() => file.current?.click()}>사진 첨부</BigButton>
                  <input ref={file} type="file" accept="image/*" capture="environment" multiple className="hidden" onChange={(e) => { void onFiles(e.target.files); e.target.value = ""; }} />
                  {files.map((f, i) => (
                    <span key={`${f.name}${i}`} className="rounded bg-slate-100 px-2 py-1 text-base">{f.name}
                      <button type="button" className="ml-2 font-bold text-red-700" onClick={() => setFiles((c) => c.filter((_, k) => k !== i))}>×</button></span>
                  ))}
                </div>
                <div className="flex gap-3">
                  <BigButton tone="primary" disabled={busy || !!problem || !funcs.includes("QI.REQ")} onClick={() => void submit()}>요청</BigButton>
                  {problem && <span className="self-center text-base text-slate-500">{problem}</span>}
                </div>
              </>
            )}
          </section>

          <section>
            <div className="mb-1 text-lg font-semibold">이 작업지시의 검사 요청</div>
            {rows.length === 0 ? <div className="text-slate-500">요청이 없습니다.</div> : (
              <table className="w-full border-collapse text-left">
                <thead><tr><Th>번호</Th><Th>활동 · 대상</Th><Th>희망</Th><Th>상태</Th><Th> </Th></tr></thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.req_seq}>
                      <Td className="whitespace-nowrap">{r.req_no}</Td>
                      <Td>{r.act_name} · {r.target_text ?? r.target_kind}{r.note ? <div className="text-sm text-slate-500">{r.note}</div> : null}
                        {r.reject_reason ? <div className="text-sm text-red-700">반려: {r.reject_reason}</div> : null}</Td>
                      <Td className="whitespace-nowrap">{mdhm(r.want_at)}</Td>
                      <Td className="whitespace-nowrap font-semibold">{r.status_name}{r.overdue ? <div className="text-sm text-red-700">통지 기한 지남</div> : null}</Td>
                      <Td>
                        <div className="flex flex-wrap gap-2">
                          {canCancelReq(r, worker.worker_seq, funcs) && <BigButton className="min-h-12" disabled={busy} onClick={() => void run(() => cancelRequest(r.req_seq), "요청을 취소했습니다.")}>취소</BigButton>}
                          {canAcceptReq(r, funcs) && <BigButton className="min-h-12" tone="primary" disabled={busy} onClick={() => void run(async () => {
                            const a = await acceptRequest(r.req_seq);
                            if (a.overdue > 0) setWarns([`통지 기한이 지난 통지가 ${a.overdue}건 있습니다.`]);
                          }, "접수했습니다.")}>접수</BigButton>}
                          {canRejectReq(r, funcs) && <BigButton className="min-h-12" disabled={busy} onClick={() => setReject({ row: r, reason: "" })}>반려</BigButton>}
                        </div>
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
        </>
      )}
      {reject && (
        <Modal title={`반려 — ${reject.row.req_no}`} footer={<>
          <BigButton onClick={() => setReject(null)}>닫기</BigButton>
          <BigButton tone="danger" disabled={busy || !reject.reason.trim()} onClick={() => { const r = reject; setReject(null); void run(() => rejectRequest(r.row.req_seq, r.reason.trim()), "반려했습니다."); }}>반려</BigButton>
        </>}>
          <TextField label="반려 사유★" value={reject.reason} onChange={(v) => setReject({ ...reject, reason: v })} />
        </Modal>
      )}
    </Modal>
  );
}
