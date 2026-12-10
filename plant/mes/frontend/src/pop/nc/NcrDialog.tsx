// P05-07 부적합 발행 (05 5.7절, 7.11절). 구역: 여는 곳과 맥락 / 대상 / 작업지시 / 내용 / 버튼 [초안 저장] [발행] [닫기].
// 두 여는 길 — ① 검사 창이 불합격 확정 뒤 `open_ncr`로(검사가 만든 초안이 있으면 서버가 `existing`으로 알려 이어서 연다)
// ② 생산품목의 [부적합관리](작업지시·실적 + 패널이 알린 대상). 대상이 비어 있으면 창 안에서 구분·번호로 넣는다.
// 무엇이 필수·무엇이 막히는지는 서버가 준 form 값(buttons·error)을 그대로 보이고, 오류는 서버 message 그대로다.
import { useCallback, useEffect, useRef, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import type { PopDialogProps } from "../panels";
import { reloadMain } from "../pp/ppStore";
import { Choice, ErrorLine, InfoLine, TextField } from "../pp/ui";
import { fileToB64, getNcrForm, saveNcr, errMsg, type FileB64, type NcrForm, type NcrSaved, type NcTargetIn } from "./ncApi";
import {
  actButton, buildBody, ctxOf, ctxTargets, savedLines, EMPTY_STATE, existingText, initState, jointExtra, manualTarget, mergeState, rowToTarget, targetLine, targetText,
  TARGET_KINDS, type FormState, type NcAct,
} from "./ncLogic";

const LBL = "mb-1 block text-base font-semibold text-slate-600";

export function NcrDialog({ ctx, onClose }: PopDialogProps) {
  const [targets, setTargets] = useState<NcTargetIn[]>(() => ctxTargets(ctx));
  const [form, setForm] = useState<NcrForm | null>(null);
  const [st, setSt] = useState<FormState>(EMPTY_STATE);
  const [files, setFiles] = useState<FileB64[]>([]);
  const [kind, setKind] = useState<string>("이음");
  const [no, setNo] = useState("");
  const [rev, setRev] = useState("");
  const [qty, setQty] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<NcrSaved | null>(null);
  const first = useRef(true);
  const seq = useRef(0);
  const fileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async (list: NcTargetIn[], back?: NcTargetIn[]) => {
    const my = ++seq.current;
    setErr("");
    try {
      const f = await getNcrForm(ctxOf(ctx, list));
      if (my !== seq.current) return;
      setForm(f);
      setSt((prev) => (first.current ? initState(f) : mergeState(prev, f)));
      first.current = false;
      // 서버가 확인한 대상(번호표 키가 붙은 것)으로 바꿔 둔다
      if (f.targets.length === list.length) setTargets(f.targets.map(rowToTarget));
    } catch (e) {
      if (my !== seq.current) return;
      if (back) setTargets(back);  // 방금 넣은 대상이 거절되면(다른 공장 403 등) 그 줄을 빼고 앞 상태로 되돌린다
      setErr(errMsg(e, "부적합 창 값을 받지 못했습니다."));
    }
  }, [ctx]);
  useEffect(() => { void load(ctxTargets(ctx)); }, [load, ctx]);

  const addTarget = () => {
    const t = manualTarget(kind, no, rev, qty);
    if (!t) { setErr("대상 번호를 넣으십시오."); return; }
    const next = [...targets, t];
    setTargets(next); setNo(""); setRev(""); setQty("");
    void load(next, targets);
  };
  const removeTarget = (i: number) => {
    const next = targets.filter((_, k) => k !== i);
    setTargets(next);
    void load(next);
  };

  const pick = async (fl: FileList | null) => {
    if (!fl || !fl.length) return;
    try { const add = await Promise.all(Array.from(fl).map(fileToB64)); setFiles((cur) => [...cur, ...add]); }
    catch { setErr("사진을 읽지 못했습니다."); }
    if (fileRef.current) fileRef.current.value = "";
  };

  const draftBtn = actButton(form, "초안", st, busy, !!done);
  const issueBtn = actButton(form, "발행", st, busy, !!done);
  const save = async (act: NcAct) => {
    const b = act === "초안" ? draftBtn : issueBtn;
    if (!form || !b.enabled) { setErr(b.reason); return; }
    setBusy(true); setErr("");
    try {
      const r = await saveNcr(buildBody(ctxOf(ctx, targets), act, st, files));
      setDone(r);
      await reloadMain();
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const set = (p: Partial<FormState>) => setSt((s) => ({ ...s, ...p }));
  const wo = form?.wo;
  const reasonLine = (b: { enabled: boolean; reason: string }) => (!b.enabled && b.reason && !done ? <span className="text-base text-slate-500">{b.reason}</span> : null);

  return (
    <Modal
      title="부적합 발행"
      wide
      footer={<>
        <div className="mr-auto flex flex-col justify-center">{reasonLine(issueBtn)}{reasonLine(draftBtn)}</div>
        <BigButton onClick={onClose} disabled={busy}>닫기</BigButton>
        <BigButton disabled={!draftBtn.enabled} onClick={() => void save("초안")}>초안 저장</BigButton>
        <BigButton tone="primary" disabled={!issueBtn.enabled} onClick={() => void save("발행")}>발행</BigButton>
      </>}
    >
      <div className="flex flex-col gap-4">
        {/* 여는 곳과 맥락 */}
        {wo && (
          <div className="text-lg">
            발견한 작업지시 <b>{wo.erp_wo_no}</b>{wo.proc_name ? ` · ${wo.proc_name}` : ""}
            {form?.found_insp && <> · 발견 검사번호 <b>{form.found_insp.insp_no}</b></>}
          </div>
        )}
        {form && existingText(form) && <InfoLine msg={existingText(form)} />}

        {/* 대상 */}
        <section>
          <div className={LBL}>대상 ★ {targetText(form) && <span className="font-normal">— {targetText(form)}</span>}</div>
          {form && form.targets.length > 0 ? (
            <ul className="flex flex-col gap-1">
              {form.targets.map((r, i) => (
                <li key={`${r.target_kind}-${r.target_no}-${i}`} className="flex items-center gap-3 rounded border border-slate-300 px-3 py-1 text-lg">
                  <span className="font-semibold">{targetLine(r)}</span>
                  <span className="text-base text-slate-500">{jointExtra(r)}</span>
                  <BigButton tone="ghost" className="ml-auto min-h-10 py-0" disabled={busy || !!done} onClick={() => removeTarget(i)}>빼기</BigButton>
                </li>
              ))}
            </ul>
          ) : (
            <div className="text-slate-500">{form ? "대상이 없습니다. 아래에서 구분과 번호를 넣으십시오." : "읽는 중…"}</div>
          )}
          {form?.error && <div className="mt-2"><ErrorLine msg={form.error.message} /></div>}
          {!done && (
            <div className="mt-2 flex flex-wrap items-end gap-3">
              <Choice items={TARGET_KINDS.map((k) => ({ id: k, label: k }))} value={kind as (typeof TARGET_KINDS)[number]} onPick={setKind} label="구분" />
              <TextField className="w-56" label="번호" value={no} onChange={setNo} />
              {kind === "이음" ? <TextField className="w-24" label="차수" value={rev} onChange={setRev} /> : <TextField className="w-24" label="수량" value={qty} onChange={setQty} />}
              <BigButton disabled={busy} onClick={addTarget}>대상 추가</BigButton>
            </div>
          )}
        </section>

        {/* 작업지시 */}
        {form?.defect_wo && (
          <div className="text-lg">결함을 만든 작업지시 ★ <b>{form.defect_wo.erp_wo_no}</b>{form.defect_wo.proc_cd ? ` (${form.defect_wo.proc_cd})` : ""}</div>
        )}

        {/* 내용 */}
        {form && (
          <section className="flex flex-col gap-3">
            <Choice items={form.via_options.map((v) => ({ id: v, label: v }))} value={st.found_via} onPick={(v) => set({ found_via: v })} label="발견경로 ★" />
            <label className="block">
              <span className={LBL}>불량유형 ★</span>
              <select
                value={st.defect_type_seq ?? ""}
                onChange={(e) => set({ defect_type_seq: e.target.value ? Number(e.target.value) : null })}
                className="h-14 w-full rounded-lg border-2 border-slate-400 bg-white px-3 text-xl"
              >
                <option value="">고르십시오</option>
                {form.defect_types.map((d) => <option key={d.defect_type_seq} value={d.defect_type_seq}>{d.defect_type_name}</option>)}
              </select>
            </label>
            <label className="block">
              <span className={LBL}>불량원인</span>
              <select value={st.defect_cause_cd} onChange={(e) => set({ defect_cause_cd: e.target.value })} className="h-14 w-full rounded-lg border-2 border-slate-400 bg-white px-3 text-xl">
                <option value="">(비워 둠)</option>
                {form.defect_causes.map((d) => <option key={d.defect_cause_seq} value={d.defect_cause_cd}>{d.defect_cause_name}</option>)}
              </select>
            </label>
            <TextField label="부적합 내용 ★" value={st.content} onChange={(v) => set({ content: v })} />
            <Choice
              items={[{ id: "", label: "(비워 둠)" }, ...form.disp_options.map((v) => ({ id: v, label: v }))]}
              value={st.proposed_disp}
              onPick={(v) => set({ proposed_disp: v })}
              label="제안 처리유형 (결정은 품질책임자)"
            />
            <div className="flex flex-wrap items-center gap-3">
              <input ref={fileRef} type="file" accept="image/*" capture="environment" multiple className="hidden" onChange={(e) => void pick(e.target.files)} />
              <BigButton disabled={busy || !!done} onClick={() => fileRef.current?.click()}>사진 찍기</BigButton>
              <span className="text-base text-slate-600">{files.length ? `사진 ${files.length}장: ${files.map((f) => f.name).join(", ")}` : "사진(선택)"}</span>
              {files.length > 0 && !done && <BigButton tone="ghost" className="min-h-10 py-0" onClick={() => setFiles([])}>사진 지우기</BigButton>}
            </div>
          </section>
        )}

        <ErrorLine msg={err} />
        {done && savedLines(done).map((l) => <InfoLine key={l} msg={l} />)}
      </div>
    </Modal>
  );
}
