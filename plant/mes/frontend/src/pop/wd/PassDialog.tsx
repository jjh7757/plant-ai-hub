// P04-03 패스 기록 (04 5.3절). 위: 이음번호·차수·지금까지의 패스 / 입력: 층★·용접사★·프로세스(회색)·재료 Lot★·지름·자세·예열·층간·전류·전압 /
// 검사 결과 줄(`passes/check`, 저장 안 함) / [패스 시작] [패스 끝] [취소] [내 자격].
// ctx: { wo_seq, joint_seq } — 패널의 [패스] 버튼이 연다. 시작할 때 서버가 7.9절의 검사를 다시 돌린다(용접하기 전에 막는다).
// `other_wo`(다른 작업지시로 불출된 재료)는 확인 창 뒤 `confirm_other_wo`를 실어 다시 보낸다.
import { useEffect, useMemo, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import { usePop } from "../context";
import type { PopDialogProps } from "../panels";
import { errCode, errDetail, errMsg } from "../pp/ppApi";
import { reloadMain } from "../pp/ppStore";
import { Choice, ErrorLine, InfoLine, NumField, Td, TextField, Th, useConfirm } from "../pp/ui";
import { getIssues, type ConsIssue } from "./consApi";
import { ctxNum, useWeldScene } from "./useWeldScene";
import { postPassCancel, postPassCheck, postPassEnd, postPassStart, type PassCheck } from "./weldApi";
import {
  blockLine, buildPassBody, hhmm, layerDia, layerOptions, layerProcess, openPasses, passError, qualText, readConfirm, repairText, tempRequirement, welderChoices,
  type PassDraft,
} from "./weldLogic";

export function PassDialog({ ctx, onClose }: PopDialogProps) {
  const { worker, openDialog } = usePop();
  const woSeq = ctxNum(ctx, "wo_seq");
  const jointSeq = ctxNum(ctx, "joint_seq");
  const { view, card, loadErr, reload } = useWeldScene(woSeq, jointSeq);
  const [confirm, confirmNode] = useConfirm();

  const [layer, setLayer] = useState("");
  const [welderSeq, setWelderSeq] = useState<number | null>(worker.worker_seq);
  const [issueSeq, setIssueSeq] = useState<number | null>(null);
  const [dia, setDia] = useState("");
  const [position, setPosition] = useState("");
  const [preheat, setPreheat] = useState("");
  const [interpass, setInterpass] = useState("");
  const [amp, setAmp] = useState("");
  const [volt, setVolt] = useState("");
  const [purge, setPurge] = useState(false);
  const [issues, setIssues] = useState<ConsIssue[]>([]);
  const [check, setCheck] = useState<PassCheck | null>(null);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);

  const layers = useMemo(() => layerOptions(card?.wps), [card?.wps]);
  useEffect(() => {
    if (!card || layer) return;
    const n = card.passes.filter((p) => p.status_name !== "취소").length;
    setLayer(n === 0 ? (layers.includes("루트") ? "루트" : layers[0]) : (layers.includes("필러") ? "필러" : layers[0]));
  }, [card, layer, layers]);
  useEffect(() => { getIssues(true).then(setIssues).catch((e) => setErr(errMsg(e, "불출 목록을 받지 못했습니다."))); }, []);
  // 층이 바뀌면 검사 결과·지름 기본값을 지운다
  useEffect(() => { setCheck(null); setDia(""); }, [layer, welderSeq, issueSeq]);

  const welders = useMemo(() => welderChoices(view?.welders ?? [], { worker_seq: worker.worker_seq, name: worker.name }), [view, worker.worker_seq, worker.name]);
  const stamp = welders.find((w) => w.worker_seq === welderSeq)?.stamp ?? null;
  const myIssues = issues.filter((i) => !stamp || i.stamp_no === stamp);
  const opened = openPasses(card);
  const passCount = card?.passes.filter((p) => p.status_name !== "취소").length ?? 0;
  const isRework = !!view?.head.is_rework;
  const req = tempRequirement(layer, isRework, passCount);
  const purgeShown = !!card?.wps.purge_required && (layer === "가용접" || layer === "루트");

  const draft: PassDraft = {
    woSeq: woSeq ?? 0, jointSeq: jointSeq ?? 0, layer, welderSeq, issueSeq, dia, position, preheat, interpass, amp, volt, purge, purgeShown, note: "",
    isRework, passCount,
  };
  const problem = passError(draft);
  const noResult = !!view && !view.open_result;

  const after = async (msg: string) => { setInfo(msg); void reloadMain(); await reload(); };

  const doCheck = async () => {
    if (problem) { setErr(problem); return; }
    setBusy(true); setErr(""); setInfo("");
    try { setCheck(await postPassCheck(buildPassBody(draft))); }
    catch (e) { setCheck(null); setErr(blockLine(errCode(e), errMsg(e))); }
    finally { setBusy(false); }
  };

  const doStart = async () => {
    if (problem) { setErr(problem); return; }
    setBusy(true); setErr(""); setInfo("");
    const flags: Record<string, boolean> = {};
    try {
      for (let n = 0; n < 3; n++) {
        try {
          const r = await postPassStart(buildPassBody(draft, flags));
          setCheck(null);
          setIssueSeq(null); setPreheat(""); setInterpass("");
          await after(`${r.joint_no} 패스 ${r.pass_no} 시작 — 용접이 끝나면 [패스 끝]을 누르십시오.${r.warnings.length ? ` ${r.warnings.join(" ")}` : ""}`);
          return;
        } catch (e) {
          const c = errCode(e) === "confirm_required" ? readConfirm(errDetail(e)) : null;
          if (!c || flags[c.flag]) throw e;
          if (!(await confirm(c.message, c.yes, "취소"))) { setErr("시작하지 않았습니다."); return; }
          flags[c.flag] = true;
        }
      }
    } catch (e) {
      const d = errDetail(e);
      setErr(blockLine(errCode(e), errMsg(e)));
      // 7.9절의 막힘은 검사 줄 전부를 같이 준다 — 줄마다 통과·막힘을 보인다
      const lines = Array.isArray(d.lines) ? (d.lines as PassCheck["lines"]) : null;
      if (lines) setCheck({ ok: false, block_code: errCode(e), message: errMsg(e), stage: "pass", lines, warnings: [], confirm: null, qual: null });
      void reloadMain();   // 막힘 알림이 남았을 수 있다
    } finally { setBusy(false); }
  };

  const doEnd = async (passSeq: number) => {
    setBusy(true); setErr(""); setInfo("");
    try { const r = await postPassEnd(passSeq); await after(`${r.joint_no} 패스 끝 ${hhmm(r.end_at)}`); }
    catch (e) { setErr(blockLine(errCode(e), errMsg(e))); }
    finally { setBusy(false); }
  };
  const doCancel = async (passSeq: number) => {
    if (!(await confirm("진행 중 패스를 취소합니다. 기록은 `취소`로 남습니다. 취소합니까?", "취소함", "아니오"))) return;
    setBusy(true); setErr(""); setInfo("");
    try { await postPassCancel(passSeq); await after("패스를 취소했습니다."); }
    catch (e) { setErr(errMsg(e)); }
    finally { setBusy(false); }
  };

  const j = card?.joint;
  const proc = layerProcess(card?.wps, layer);
  const wpsDia = layerDia(card?.wps, layer);
  return (
    <Modal
      title="패스 기록" wide
      footer={
        <>
          <BigButton onClick={onClose}>닫기</BigButton>
          <BigButton onClick={() => openDialog("P04-08")}>내 자격</BigButton>
          <BigButton disabled={busy || !card || !!problem} onClick={() => void doCheck()}>검사</BigButton>
          <BigButton tone="primary" disabled={busy || !card || !!problem || noResult || !card.buttons.pass_start.enabled} onClick={() => void doStart()}>패스 시작</BigButton>
        </>
      }
    >
      <div className="space-y-3">
        <ErrorLine msg={loadErr || err} />
        <InfoLine msg={info} />
        {!card ? <div className="text-slate-400">{loadErr ? "" : "불러오는 중…"}</div> : (
          <>
            <div className="flex flex-wrap gap-x-4 text-lg">
              <b>{j!.joint_no}</b><span>{repairText(card.rev)}</span><span>다음 패스 번호 자동</span><span>{card.wps.text ?? "WPS 없음"}</span>
            </div>
            {noResult && <div className="text-red-700">작업을 시작한 뒤에 기록할 수 있습니다.</div>}
            {!card.buttons.pass_start.enabled && <div className="text-red-700">{card.buttons.pass_start.reason}</div>}

            <section>
              <div className="mb-1 text-base font-semibold text-slate-600">지금까지의 패스</div>
              {card.passes.length === 0 ? <div className="text-slate-500">패스 없음</div> : (
                <table className="w-full border-collapse text-left">
                  <thead><tr><Th>번호</Th><Th>층</Th><Th>용접사</Th><Th>시작~끝</Th><Th>상태</Th><Th> </Th></tr></thead>
                  <tbody>
                    {card.passes.map((p) => (
                      <tr key={p.pass_seq} className={p.status_name === "진행" ? "bg-red-50 font-semibold text-red-800" : p.status_name === "취소" ? "text-slate-400 line-through" : ""}>
                        <Td>{p.pass_no}</Td><Td>{p.layer_kind_name}</Td><Td>{p.stamp ?? ""}</Td><Td className="whitespace-nowrap">{hhmm(p.start_at)}~{p.end_at ? hhmm(p.end_at) : ""}</Td><Td>{p.status_name}</Td>
                        <Td>
                          {p.status_name === "진행" && (
                            <span className="flex gap-2">
                              <BigButton tone="primary" className="min-h-12" disabled={busy || !p.mine} onClick={() => void doEnd(p.pass_seq)}>패스 끝</BigButton>
                              <BigButton tone="danger" className="min-h-12" disabled={busy || !p.mine} onClick={() => void doCancel(p.pass_seq)}>취소</BigButton>
                            </span>
                          )}
                        </Td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {opened.length > 0 && <div className="mt-1 text-sm text-slate-600">[패스 끝]은 진행 중 패스를 기록한 사람이나 그 용접사가 누릅니다. [취소]는 시작 뒤 10분 안에만 됩니다. 끝내지 않으면 실적 종료 때 자동으로 닫힙니다.</div>}
            </section>

            <section className="space-y-3 rounded border border-slate-300 p-3">
              <Choice label="층★" items={layers.map((l) => ({ id: l, label: l }))} value={layer} onPick={setLayer} />
              <div>
                <div className="mb-1 text-base font-semibold text-slate-600">용접사★ (이 실적에 용접사로 든 사람, 기본은 로그인한 사람)</div>
                <div className="flex flex-wrap gap-2">
                  {welders.map((w) => (
                    <BigButton key={w.worker_seq} tone={w.worker_seq === welderSeq ? "primary" : "neutral"} onClick={() => { setWelderSeq(w.worker_seq); setIssueSeq(null); }}>
                      {w.label}{w.quals.length > 0 && <span className="ml-1 text-sm opacity-80">{qualText(w.quals)}</span>}
                    </BigButton>
                  ))}
                </div>
              </div>
              <div className="text-lg">프로세스 <span className="rounded bg-slate-200 px-2 text-slate-600">{proc ?? "층에서 정해짐"}</span></div>
              <div>
                <div className="mb-1 text-base font-semibold text-slate-600">재료 Lot★ (그 용접사에게 사용중으로 불출된 Lot)</div>
                <div className="flex flex-wrap gap-2">
                  {myIssues.map((i) => (
                    <BigButton key={i.issue_seq} tone={i.issue_seq === issueSeq ? "primary" : "neutral"} onClick={() => setIssueSeq(i.issue_seq)}>
                      {i.aws_class} {i.lot_no} <span className="text-sm opacity-80">{i.tag_no} · {i.qty_issued}{i.unit_cd}{i.status_name === "한도초과" ? " · 한도초과" : ""}</span>
                    </BigButton>
                  ))}
                  {myIssues.length === 0 && <span className="text-slate-500">사용중인 불출이 없습니다. [용접재료]에서 불출받으십시오.</span>}
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <NumField label={`예열(°C)${req.preheat ? "★" : ""}`} value={preheat} onChange={setPreheat} />
                <NumField label={`층간(°C)${req.interpass ? "★" : ""}`} value={interpass} onChange={setInterpass} />
                <NumField label={`지름(mm)${wpsDia ? ` 기본 ${wpsDia}` : ""}`} value={dia} onChange={setDia} />
                <NumField label="전류(A)" value={amp} onChange={setAmp} />
                <NumField label="전압(V)" value={volt} onChange={setVolt} />
                <TextField label={`자세 (기본 ${j!.weld_position ?? "이음 자세"})`} value={position} onChange={setPosition} className="w-48" />
              </div>
              {purgeShown && (
                <label className="flex items-center gap-2 text-xl"><input type="checkbox" className="h-7 w-7" checked={purge} onChange={(e) => setPurge(e.target.checked)} />내부 퍼지 준비 (WPS가 요구함)</label>
              )}
              {problem && <div className="text-sm text-slate-500">{problem}</div>}
            </section>

            {check && (
              <section className="rounded border border-slate-300 p-3">
                <div className={`mb-1 text-lg font-semibold ${check.ok ? "text-emerald-700" : "text-red-700"}`}>
                  {check.ok ? "검사 통과 — [패스 시작]을 누르십시오." : blockLine(check.block_code, check.message)}
                </div>
                {check.lines.length > 0 && (
                  <ul className="space-y-0.5">
                    {check.lines.map((l, i) => (
                      <li key={`${l.item}${i}`} className={l.ok ? "text-emerald-800" : "font-semibold text-red-700"}>
                        {l.ok ? "통과" : "막힘"} · {l.item}{l.message ? ` — ${l.message}` : ""}
                      </li>
                    ))}
                  </ul>
                )}
                {check.confirm && <div className="mt-1 text-amber-800">시작할 때 확인 창이 뜹니다: {check.confirm.message}</div>}
                {check.warnings.map((w) => <div key={w} className="text-amber-800">{w}</div>)}
              </section>
            )}
          </>
        )}
      </div>
      {confirmNode}
    </Modal>
  );
}
