// P04-02 취부 기록 (04 5.2절). 위: 이음번호·차수·유형·WPS·자세·외경·두께 / 모재 A★·B★(QR로 읽거나 일람표 값) / 측정: 루트 간격★·단차★·개선 각도·☐개선면 청결·☐내부 퍼지 준비 /
// 가용접 ☐(용접사★·재료 Lot★·예열★) / 판정★·메모 / [저장] [닫기].
// ctx: { wo_seq, joint_seq } — 패널의 [취부] 버튼이 연다. 모재 투입 확인(`base_input`)·다른 작업지시 재료(`other_wo`)는 확인 창 뒤 확인 값을 실어 다시 보낸다.
import { useEffect, useMemo, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import { usePop } from "../context";
import type { PopDialogProps } from "../panels";
import { errCode, errDetail, errMsg } from "../pp/ppApi";
import { reloadMain } from "../pp/ppStore";
import { Choice, ErrorLine, InfoLine, NumField, TextField, useConfirm } from "../pp/ui";
import { getIssues, type ConsIssue } from "./consApi";
import { ctxNum, useWeldScene } from "./useWeldScene";
import { postFitup, scanCode, type BaseMat, type ScanBase } from "./weldApi";
import { baseRejectText, blockLine, buildFitupBody, fitupError, qualText, readConfirm, repairText, welderChoices, type FitupDraft } from "./weldLogic";

type Side = "A" | "B";
type BaseSel = { kind: string; seq: number; no: string; heat: string | null; p_no: string | null; inputted?: boolean | null };

const fromCard = (b: BaseMat | null): BaseSel | null => (b && b.seq ? { kind: b.kind_name ?? String(b.kind ?? ""), seq: b.seq, no: b.no ?? "—", heat: b.heat, p_no: b.p_no } : null);
const baseText = (b: BaseSel | null) => (b ? `${b.no} · 용해 ${b.heat ?? "—"} · ${b.p_no ? `P${b.p_no.replace(/^P/i, "")}` : "P번호 없음"}${b.inputted === false ? " · 투입 전" : b.inputted ? " · 투입됨" : ""}` : "읽지 않음");

export function FitupDialog({ ctx, onClose }: PopDialogProps) {
  const { worker } = usePop();
  const woSeq = ctxNum(ctx, "wo_seq");
  const jointSeq = ctxNum(ctx, "joint_seq");
  const { view, card, loadErr, reload } = useWeldScene(woSeq, jointSeq);
  const [confirm, confirmNode] = useConfirm();

  const [baseA, setBaseA] = useState<BaseSel | null>(null);
  const [baseB, setBaseB] = useState<BaseSel | null>(null);
  const [side, setSide] = useState<Side>("A");
  const [code, setCode] = useState("");
  const [gap, setGap] = useState("");
  const [hilo, setHilo] = useState("");
  const [bevel, setBevel] = useState("");
  const [clean, setClean] = useState(false);
  const [purge, setPurge] = useState(false);
  const [judge, setJudge] = useState<"" | "합격" | "불합격">("");
  const [note, setNote] = useState("");
  const [tackOn, setTackOn] = useState(false);
  const [tackWelder, setTackWelder] = useState<number | null>(worker.worker_seq);
  const [tackIssue, setTackIssue] = useState<number | null>(null);
  const [tackPreheat, setTackPreheat] = useState("");
  const [issues, setIssues] = useState<ConsIssue[]>([]);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [warns, setWarns] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);

  // 일람표 값이 모재의 처음 값
  useEffect(() => {
    if (!card) return;
    setBaseA((cur) => cur ?? fromCard(card.base_a));
    setBaseB((cur) => cur ?? fromCard(card.base_b));
  }, [card]);
  // 가용접을 켤 때만 열린 불출을 읽는다
  useEffect(() => {
    if (!tackOn || issues.length > 0) return;
    getIssues(true).then(setIssues).catch((e) => setErr(errMsg(e, "불출 목록을 받지 못했습니다.")));
  }, [tackOn, issues.length]);

  const welders = useMemo(() => welderChoices(view?.welders ?? [], { worker_seq: worker.worker_seq, name: worker.name }), [view, worker.worker_seq, worker.name]);
  const tackStamp = welders.find((w) => w.worker_seq === tackWelder)?.stamp ?? null;
  const myIssues = issues.filter((i) => !tackStamp || i.stamp_no === tackStamp);
  const purgeRequired = !!card?.wps.purge_required;

  const draft: FitupDraft = {
    woSeq: woSeq ?? 0, jointSeq: jointSeq ?? 0, gap, hilo, bevel, clean, purge, purgeRequired, judge, note,
    baseA: baseA && { kind: baseA.kind, seq: baseA.seq }, baseB: baseB && { kind: baseB.kind, seq: baseB.seq },
    tackOn, tackWelder, tackIssue, tackPreheat,
  };
  const problem = fitupError(draft);
  const blocked = !card || !card.buttons.fitup.enabled || !!view && !view.open_result;

  const doScan = async () => {
    const t = code.trim();
    if (!t || !woSeq) return;
    setErr(""); setInfo("");
    try {
      const r = await scanCode(t, woSeq);
      if (r.kind === "이음") { setErr("이음 꼬리표입니다. 모재(피스·식별표·생산 Lot)의 QR을 읽으십시오."); return; }
      const b = r as ScanBase;
      const sel: BaseSel = { kind: b.kind, seq: b.seq, no: b.no, heat: b.heat, p_no: b.p_no, inputted: b.inputted };
      if (side === "A") { setBaseA(sel); setSide("B"); } else setBaseB(sel);
      setCode("");
    } catch (e) { setErr(errMsg(e, "읽은 글을 찾지 못했습니다.")); }
  };

  const save = async () => {
    if (!woSeq || !jointSeq || problem) return;
    setBusy(true); setErr(""); setInfo("");
    const flags: Record<string, boolean> = {};
    try {
      for (let n = 0; n < 4; n++) {
        try {
          const r = await postFitup(buildFitupBody(draft, flags));
          setSaved(true);
          setWarns(r.warnings);
          setInfo(`${r.joint_no} 취부 ${r.judge_name}${r.is_refit ? "(재취부)" : ""} 저장 — 이음 상태 ${r.joint_status_name}${r.judge_name === "불합격" ? ". 다시 맞춘 뒤 새 취부를 넣으십시오." : ""}`);
          void reloadMain();
          await reload();
          return;
        } catch (e) {
          const d = errDetail(e);
          const c = errCode(e) === "confirm_required" ? readConfirm(d) : null;
          if (!c || flags[c.flag]) throw e;
          if (!(await confirm(c.message, c.yes, "취소"))) { setErr("저장하지 않았습니다."); return; }
          flags[c.flag] = true;
        }
      }
    } catch (e) {
      const code2 = errCode(e);
      const msg = code2 === "WD_BASE_INPUT_REJECTED" ? baseRejectText(errMsg(e), errDetail(e)) : blockLine(code2, errMsg(e));
      setErr(msg);
      void reloadMain();   // 막힘 알림이 남았을 수 있고 패널의 상태 문구가 바뀔 수 있다
    } finally { setBusy(false); }
  };

  const j = card?.joint;
  return (
    <Modal
      title="취부 기록" wide
      footer={<><BigButton onClick={onClose}>닫기</BigButton><BigButton tone="primary" disabled={busy || saved || blocked || !!problem} onClick={() => void save()}>저장</BigButton></>}
    >
      <div className="space-y-3">
        <ErrorLine msg={loadErr || err} />
        <InfoLine msg={info} />
        {warns.map((w) => <div key={w} className="text-amber-800">{w}</div>)}
        {!card ? <div className="text-slate-400">{loadErr ? "" : "불러오는 중…"}</div> : (
          <>
            <div className="flex flex-wrap gap-x-4 text-lg">
              <b>{j!.joint_no}</b><span>{repairText(card.rev)}</span><span>{j!.jt_abbr ?? ""} {j!.jt_name ?? ""}</span><span>{card.wps.text ?? "WPS 없음"}{card.wps.combo_no ? ` 조합 ${card.wps.combo_no}` : ""}</span>
              <span>자세 {j!.weld_position ?? "—"}</span><span>Ø{j!.od_mm ?? "—"} × {j!.thk_mm ?? "—"}t</span>
            </div>
            {card.buttons.fitup.enabled === false && <div className="text-red-700">{card.buttons.fitup.reason}</div>}
            {view && !view.open_result && <div className="text-red-700">작업을 시작한 뒤에 기록할 수 있습니다.</div>}

            <section className="space-y-2 rounded border border-slate-300 p-3">
              <div className="font-semibold">모재 (QR로 읽거나 일람표 값을 확인)</div>
              <div className="flex flex-wrap gap-2">
                <BigButton tone={side === "A" ? "primary" : "neutral"} onClick={() => setSide("A")}>모재 A {baseA ? "✓" : ""}</BigButton>
                <span className="self-center">{baseText(baseA)}</span>
              </div>
              <div className="flex flex-wrap gap-2">
                <BigButton tone={side === "B" ? "primary" : "neutral"} onClick={() => setSide("B")}>모재 B {baseB ? "✓" : ""}</BigButton>
                <span className="self-center">{baseText(baseB)}</span>
              </div>
              <div className="flex flex-wrap items-end gap-2">
                <TextField label={`모재 ${side} QR (스캐너가 읽으면 여기에 들어옵니다)`} value={code} onChange={(v) => setCode(v.toUpperCase())} className="w-96" />
                <BigButton disabled={!code.trim()} onClick={() => void doScan()}>읽기</BigButton>
              </div>
            </section>

            <section className="space-y-2 rounded border border-slate-300 p-3">
              <div className="font-semibold">측정</div>
              <div className="flex flex-wrap gap-2">
                <NumField label="루트 간격(mm)★" value={gap} onChange={setGap} />
                <NumField label="단차(mm)★" value={hilo} onChange={setHilo} />
                <NumField label="개선 각도(°)" value={bevel} onChange={setBevel} />
              </div>
              <div className="flex flex-wrap gap-6 text-xl">
                <label className="flex items-center gap-2"><input type="checkbox" className="h-7 w-7" checked={clean} onChange={(e) => setClean(e.target.checked)} />개선면 청결</label>
                <label className="flex items-center gap-2"><input type="checkbox" className="h-7 w-7" checked={purge} onChange={(e) => setPurge(e.target.checked)} />내부 퍼지 준비{purgeRequired ? "★ (WPS가 요구함)" : ""}</label>
              </div>
            </section>

            <section className="space-y-2 rounded border border-slate-300 p-3">
              <label className="flex items-center gap-2 text-xl font-semibold"><input type="checkbox" className="h-7 w-7" checked={tackOn} onChange={(e) => setTackOn(e.target.checked)} />가용접 함</label>
              {tackOn && (
                <>
                  <div>
                    <div className="mb-1 text-base font-semibold text-slate-600">용접사★ (이 실적에 용접사로 든 사람)</div>
                    <div className="flex flex-wrap gap-2">
                      {welders.map((w) => (
                        <BigButton key={w.worker_seq} tone={w.worker_seq === tackWelder ? "primary" : "neutral"} onClick={() => { setTackWelder(w.worker_seq); setTackIssue(null); }}>
                          {w.label}{w.quals.length > 0 && <span className="ml-1 text-sm opacity-80">{qualText(w.quals)}</span>}
                        </BigButton>
                      ))}
                    </div>
                  </div>
                  <div>
                    <div className="mb-1 text-base font-semibold text-slate-600">재료 Lot★ (그 용접사에게 사용중으로 불출된 것)</div>
                    <div className="flex flex-wrap gap-2">
                      {myIssues.map((i) => (
                        <BigButton key={i.issue_seq} tone={i.issue_seq === tackIssue ? "primary" : "neutral"} onClick={() => setTackIssue(i.issue_seq)}>{i.aws_class} {i.lot_no} <span className="text-sm opacity-80">{i.tag_no}</span></BigButton>
                      ))}
                      {myIssues.length === 0 && <span className="text-slate-500">사용중인 불출이 없습니다. [용접재료]에서 불출받으십시오.</span>}
                    </div>
                  </div>
                  <NumField label="예열 측정값(°C)★" value={tackPreheat} onChange={setTackPreheat} />
                  <div className="text-sm text-slate-500">가용접은 층 `가용접`의 패스로 저장됩니다. 프로세스는 WPS에서 정해집니다.</div>
                </>
              )}
            </section>

            <section className="space-y-2">
              <Choice label="판정★" items={[{ id: "합격" as const, label: "합격" }, { id: "불합격" as const, label: "불합격" }]} value={judge} onPick={setJudge} />
              <TextField label="메모" value={note} onChange={setNote} />
              {judge === "불합격" && <div className="text-sm text-slate-600">불합격 판정도 기록으로 남고 이음 상태는 그대로입니다. 다시 맞춘 뒤 새 취부 기록을 넣습니다.</div>}
              {card.fitups.some((f) => f.judge_name === "합격") && <div className="text-sm text-slate-600">이미 합격한 취부가 있습니다. 새로 저장하면 &quot;재취부&quot;로 기록되고, 패스가 있으면 막힙니다.</div>}
            </section>
            {problem && <div className="text-sm text-slate-500">{problem}</div>}
          </>
        )}
      </div>
      {confirmNode}
    </Modal>
  );
}
