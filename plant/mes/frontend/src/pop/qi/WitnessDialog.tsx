// P05-08 입회 기록 (05 5.8절, 7.4절). 외부 입회(공인검사원·발주처)를 대리 기록자(로그인 작업자)가 남긴다.
//  위: 작업지시·활동, 연결할 자체 검사 기록★ / 입회자: 주체★·입회자★(명부 또는 글)·입회방식·입회 일시★ / 확인: 항목판정★·의견·조건
//  서명본★(촬영) / [저장] [확정] [닫기]. 확정은 연결한 자체 기록이 확정된 뒤에만(서버가 막고, 화면은 미리 안내한다).
// ctx(선택): { wo_seq, act_seq }.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import { usePop } from "../context";
import type { PopDialogProps } from "../panels";
import { reloadMain, usePpMain } from "../pp/ppStore";
import { Choice, ErrorLine, InfoLine, Td, TextField, Th } from "../pp/ui";
import { JUDGES, WITNESS_PARTIES, buildWitnessBody, judgeCodeMap, mdhm, witnessError, type WitnessDraft } from "./logic";
import { errMsg, fileToB64, getWitnessForm, saveWitness, type FileB64, type WitnessForm } from "./qiApi";

const nowLocal = (iso?: string) => (iso ? iso.slice(0, 16) : "");

export function WitnessDialog({ ctx, onClose }: PopDialogProps) {
  const { worker } = usePop();
  const main = usePpMain();
  const woSeq = (ctx?.wo_seq as number | undefined) ?? main?.selected?.wo.wo_seq ?? null;
  const wantAct = (ctx?.act_seq as number | undefined) ?? null;
  const [form, setForm] = useState<WitnessForm | null>(null);
  const [actSeq, setActSeq] = useState<number | null>(null);
  const [link, setLink] = useState<number | null>(null);
  const [party, setParty] = useState("");
  const [witnessSeq, setWitnessSeq] = useState<number | null>(null);
  const [freeMode, setFreeMode] = useState(false);
  const [freeName, setFreeName] = useState("");
  const [freeOrg, setFreeOrg] = useState("");
  const [way, setWay] = useState("");
  const [at, setAt] = useState("");
  const [judges, setJudges] = useState<Record<number, string>>({});
  const [opinion, setOpinion] = useState("");
  const [condition, setCondition] = useState("");
  const [files, setFiles] = useState<FileB64[]>([]);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [warns, setWarns] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  // 메인을 주기적으로 다시 읽어도 입력 중인 값이 지워지지 않게, 시각은 ref로만 읽는다
  const nowRef = useRef(main?.head.now);
  nowRef.current = main?.head.now;

  const load = useCallback(async () => {
    if (!woSeq) { setErr("작업지시를 고르지 않았습니다."); return; }
    try {
      const f = await getWitnessForm(woSeq, wantAct);
      setForm(f);
      setAt((x) => x || nowLocal(nowRef.current));
      setWay((x) => x || f.ways[0] || "");
      setActSeq((x) => x ?? f.acts[0]?.act_seq ?? null);
    } catch (e) { setErr(errMsg(e)); }
  }, [woSeq, wantAct]);
  useEffect(() => { void load(); }, [load]);

  const act = form?.acts.find((a) => a.act_seq === actSeq) ?? null;
  const parties = useMemo(() => WITNESS_PARTIES.filter((p) => act?.points.some((x) => x.insp_party_name === p)), [act]);
  const rec = act?.self_records.find((r) => r.insp_seq === link) ?? null;
  const items = rec?.items ?? [];
  const itemSeqs = items.map((i) => i.insp_item_seq);
  const cands = (act?.candidates[party] ?? []);

  // 활동을 바꾸면 연결 기록·주체를 다시 고른다(확정된 것이 앞)
  const actKey = act?.act_seq ?? null;
  useEffect(() => {
    if (!act) return;
    const recs = [...act.self_records].sort((a, b) => Number(b.status_name === "확정") - Number(a.status_name === "확정"));
    setLink(recs[0]?.insp_seq ?? null);
    setParty(parties[0] ?? "");
    setWitnessSeq(null); setFreeMode(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [actKey]);
  // 연결 기록을 바꾸면 항목판정 기본값 = 자체 기록의 판정
  const recKey = rec?.insp_seq ?? null;
  useEffect(() => {
    const m: Record<number, string> = {};
    for (const i of rec?.items ?? []) if (i.item_judge_name) m[i.insp_item_seq] = i.item_judge_name;
    setJudges(m);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [recKey]);
  useEffect(() => { setWitnessSeq(null); }, [party]);

  const draft: WitnessDraft = {
    linkInspSeq: link, party, witnessSeq: freeMode ? null : witnessSeq, freeName, freeOrg, way, at, judges, judgeCodes: judgeCodeMap(items), opinion, condition, files,
  };
  const selfConfirmed = rec?.status_name === "확정";
  const saveProblem = witnessError(draft, itemSeqs, false, selfConfirmed);
  const confirmProblem = witnessError(draft, itemSeqs, true, selfConfirmed);

  const send = async (confirm: boolean) => {
    const problem = confirm ? confirmProblem : saveProblem;
    if (problem) { setErr(problem); return; }
    setBusy(true); setErr(""); setInfo(""); setWarns([]);
    try {
      const r = await saveWitness(buildWitnessBody(draft, itemSeqs, confirm));
      setWarns(r.warnings);
      setInfo(r.confirmed ? `입회를 확정했습니다.${r.insp_no ? ` ${r.insp_no}` : ""}` : `입회 기록을 저장했습니다. 포인트 진행: ${r.run_status_name}`);
      setFiles([]);
      await load(); void reloadMain();
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  const onFiles = async (list: FileList | null) => {
    if (!list || list.length === 0) return;
    try { const add = await Promise.all(Array.from(list).map(fileToB64)); setFiles((c) => [...c, ...add]); } catch { setErr("사진을 읽지 못했습니다."); }
  };

  return (
    <Modal title="입회 기록" wide onClose={onClose}>
      <ErrorLine msg={err} /><InfoLine msg={info} />
      {warns.map((w) => <div key={w} role="status" className="mb-2 rounded bg-amber-50 px-3 py-2 text-lg text-amber-800">{w}</div>)}
      {!form ? <div className="text-slate-400">{err ? "" : "불러오는 중…"}</div> : !form.itp_ok ? (
        <div className="rounded bg-red-50 px-3 py-2 font-semibold text-red-700">ITP 미확정 — 입회를 기록할 수 없습니다.</div>
      ) : form.acts.length === 0 ? (
        <div className="text-slate-500">이 작업지시에는 외부 입회(공인검사원·발주처) 포인트가 있는 활동이 없습니다.</div>
      ) : (
        <div className="space-y-4">
          <section className="space-y-3">
            <div className="text-lg text-slate-500">작업지시 {form.erp_wo_no} · 대리 기록자 {worker.name}</div>
            <div>
              <div className="mb-1 text-base font-semibold text-slate-600">활동</div>
              <div className="flex flex-wrap gap-2">
                {form.acts.map((a) => (
                  <BigButton key={a.act_seq} tone={a.act_seq === actSeq ? "primary" : "neutral"} onClick={() => setActSeq(a.act_seq)}>
                    {a.sort_no} {a.act_name} <span className="ml-1 text-base font-normal opacity-80">{a.points.map((p) => `${p.insp_party_name} ${p.point_kind_name ?? ""} ${p.status_name ?? "미도래"}`).join(" · ")}</span>
                  </BigButton>
                ))}
              </div>
            </div>
            {act && (
              <div>
                <div className="mb-1 text-base font-semibold text-slate-600">연결할 자체 검사 기록★ (같은 활동의 자체 기록, 작성 중이어도 됨)</div>
                {act.self_records.length === 0 ? <div className="text-red-700">연결할 자체 검사 기록이 없습니다. 자체 검사를 먼저 기록하십시오.</div> : (
                  <div className="flex flex-wrap gap-2">
                    {act.self_records.map((r) => (
                      <BigButton key={r.insp_seq} tone={r.insp_seq === link ? "primary" : "neutral"} onClick={() => setLink(r.insp_seq)}>
                        {r.insp_no} <span className="ml-1 text-base font-normal opacity-80">{r.status_name}{r.judge_name ? ` · ${r.judge_name}` : ""}{r.insp_date ? ` · ${r.insp_date.slice(5, 10)}` : ""}</span>
                      </BigButton>
                    ))}
                  </div>
                )}
                {rec && !selfConfirmed && <div className="mt-1 text-base text-amber-700">자체 기록이 아직 확정 전입니다 — [저장]만 할 수 있습니다.</div>}
              </div>
            )}
          </section>

          {act && (
            <section className="space-y-3 border-t border-slate-200 pt-3">
              <div className="text-lg font-semibold">입회자</div>
              <Choice label="주체★" items={parties.map((p) => ({ id: p, label: p }))} value={party} onPick={setParty} />
              <div>
                <div className="mb-1 flex items-center gap-3 text-base font-semibold text-slate-600">
                  <span>입회자★ (외부 입회자 명부)</span>
                  <BigButton className="min-h-12 text-base" tone={freeMode ? "primary" : "neutral"} onClick={() => { setFreeMode((x) => !x); setWitnessSeq(null); }}>명부에 없음</BigButton>
                </div>
                {!freeMode ? (
                  cands.length === 0 ? <div className="text-slate-500">이 프로젝트의 {party || "주체"} 입회자가 명부에 없습니다. [명부에 없음]으로 이름·소속을 넣으십시오.</div> : (
                    <div className="flex flex-wrap gap-2">
                      {cands.map((c) => (
                        <BigButton key={c.witness_seq} tone={c.witness_seq === witnessSeq ? "primary" : "neutral"} onClick={() => setWitnessSeq(c.witness_seq)}>
                          {c.witness_name}{c.cert_text ? <span className="ml-1 text-base font-normal opacity-80">{c.cert_text}</span> : null}
                        </BigButton>
                      ))}
                    </div>
                  )
                ) : (
                  <div className="space-y-2">
                    <div className="flex gap-2"><TextField className="flex-1" label="이름★" value={freeName} onChange={setFreeName} /><TextField className="flex-1" label="소속" value={freeOrg} onChange={setFreeOrg} /></div>
                    <div className="text-sm text-slate-500">명부 밖 입회자는 기록에 글로 남습니다. 명부 등록은 05-18에서 요청하십시오.</div>
                  </div>
                )}
              </div>
              <Choice label="입회방식★" items={form.ways.map((w) => ({ id: w, label: w }))} value={way} onPick={setWay} />
              <label className="block">
                <span className="mb-1 block text-base font-semibold text-slate-600">입회 일시★</span>
                <input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} className="h-14 rounded-lg border-2 border-slate-400 bg-white px-3 text-xl" />
              </label>
            </section>
          )}

          {act && rec && (
            <section className="space-y-3 border-t border-slate-200 pt-3">
              <div className="text-lg font-semibold">확인 — 항목판정★ (입회자가 확인한 결과)</div>
              <table className="w-full border-collapse text-left">
                <thead><tr><Th>검사항목</Th><Th>자체 결과</Th><Th>입회자 판정</Th></tr></thead>
                <tbody>
                  {items.map((i) => (
                    <tr key={i.insp_item_seq}>
                      <Td>{i.insp_item_name} <span className="text-sm text-slate-500">{i.insp_item_cd}</span></Td>
                      <Td>{i.result_value ?? ""} {i.item_judge_name ?? ""}</Td>
                      <Td>
                        <div className="flex gap-2">
                          {JUDGES.map((j) => <BigButton key={j} className="min-h-12 text-lg" tone={judges[i.insp_item_seq] === j ? (j === "불합격" ? "danger" : "primary") : "neutral"} onClick={() => setJudges((m) => ({ ...m, [i.insp_item_seq]: j }))}>{j}</BigButton>)}
                        </div>
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {items.length === 0 && <div className="text-slate-500">연결한 기록에 검사 항목이 없습니다.</div>}
              <TextField label="의견" value={opinion} onChange={setOpinion} />
              <TextField label="조건" value={condition} onChange={setCondition} />
            </section>
          )}

          {act && (
            <section className="space-y-2 border-t border-slate-200 pt-3">
              <div className="text-lg font-semibold">서명본★</div>
              <div className="text-base text-slate-600">입회자가 서명한 종이(자체 성적서 출력본이나 입회 확인서)를 촬영해 첨부하십시오.</div>
              <div className="flex flex-wrap items-center gap-2">
                <BigButton onClick={() => file.current?.click()}>서명본 촬영·선택</BigButton>
                <input ref={file} type="file" accept="image/*,application/pdf" capture="environment" className="hidden" onChange={(e) => { void onFiles(e.target.files); e.target.value = ""; }} />
                {files.map((f, i) => (
                  <span key={`${f.name}${i}`} className="rounded bg-slate-100 px-2 py-1 text-base">{f.name}
                    <button type="button" className="ml-2 font-bold text-red-700" onClick={() => setFiles((c) => c.filter((_, k) => k !== i))}>×</button></span>
                ))}
              </div>
            </section>
          )}

          {act && act.records.length > 0 && (
            <section className="border-t border-slate-200 pt-3">
              <div className="mb-1 text-lg font-semibold">이미 남긴 입회 기록</div>
              <ul className="space-y-0.5">
                {act.records.map((r) => (
                  <li key={r.notice_seq}>{r.insp_party_name} · {r.outcome_name ?? ""} · {mdhm(r.outcome_at)} · 입회확인 기록 {r.insp_no ? `${r.insp_no} ${r.insp_status_name ?? ""}` : "없음"}</li>
                ))}
              </ul>
            </section>
          )}

          {act && (
            <div className="flex flex-wrap items-center gap-3 border-t border-slate-200 pt-3">
              <BigButton disabled={busy || !!saveProblem} onClick={() => void send(false)}>저장</BigButton>
              <BigButton tone="primary" disabled={busy || !!confirmProblem} onClick={() => void send(true)}>확정</BigButton>
              {(confirmProblem || saveProblem) && <span className="text-base text-slate-500">{saveProblem || confirmProblem}</span>}
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}
