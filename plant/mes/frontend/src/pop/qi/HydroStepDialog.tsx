// 수압시험 패널(QI_HYDRO)이 여는 작은 창 셋: [단계 기록](시각·압력·두 압력계 지시) · [유지 끝](유지 중 압력 강하) · [누설 확인](누설 유무·위치·육안).
// 패널 안의 지역 창이다. 처리하면 `onDone(record)`로 패널에 알린다(압력은 문자열 10진).
import { useState } from "react";
import { serverNowLocal } from "@plant/ui";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import { Choice, ErrorLine, NumField, TextField } from "../pp/ui";
import { saveHold, saveLeak, saveStep, type HydroRecord } from "./inspApi";
import { buildStepBody, leakError, stepError } from "./inspLogic";
import { errMsg } from "./qiApi";

const nowLocal = () => serverNowLocal(); // 서버 기준의 지금(시연 기준일로 옮겨진 날짜)

export function StepDialog({ inspSeq, nextNo, onClose, onDone }: { inspSeq: number; nextNo: number; onClose: () => void; onDone: (r: HydroRecord) => void }) {
  const [at, setAt] = useState(nowLocal());
  const [p, setP] = useState("");
  const [g1, setG1] = useState("");
  const [g2, setG2] = useState("");
  const [note, setNote] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const problem = stepError(p);
  const submit = async () => {
    if (problem || busy) { setErr(problem); return; }
    setBusy(true); setErr("");
    try { onDone(await saveStep(inspSeq, buildStepBody({ at, pressure: p, g1, g2, note }))); } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };
  return (
    <Modal title={`단계 기록 — ${nextNo}단계`} footer={<><BigButton onClick={onClose} disabled={busy}>닫기</BigButton><BigButton tone="primary" disabled={busy || !!problem} onClick={() => void submit()}>저장</BigButton></>}>
      <ErrorLine msg={err} />
      <div className="space-y-3">
        <label className="block"><span className="mb-1 block text-base font-semibold text-slate-600">시각</span>
          <input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} className="h-14 rounded-lg border-2 border-slate-400 bg-white px-3 text-xl" /></label>
        <div className="flex flex-wrap gap-3">
          <NumField label="압력★ MPa" value={p} onChange={setP} />
          <NumField label="압력계 1 MPa" value={g1} onChange={setG1} />
          <NumField label="압력계 2 MPa" value={g2} onChange={setG2} />
        </div>
        <TextField label="메모" value={note} onChange={setNote} />
        {problem && <div className="text-base text-slate-500">{problem}</div>}
      </div>
    </Modal>
  );
}

export function HoldEndDialog({ inspSeq, onClose, onDone }: { inspSeq: number; onClose: () => void; onDone: (r: HydroRecord) => void }) {
  const [drop, setDrop] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    setBusy(true); setErr("");
    try { onDone(await saveHold(inspSeq, { action: "end", ...(drop.trim() ? { drop_mpa: drop.trim() } : {}) })); } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };
  return (
    <Modal title="유지 끝" footer={<><BigButton onClick={onClose} disabled={busy}>닫기</BigButton><BigButton tone="primary" disabled={busy} onClick={() => void submit()}>유지 끝 기록</BigButton></>}>
      <ErrorLine msg={err} />
      <div className="mb-2 text-base text-slate-600">지금 시각으로 유지를 끝냅니다. 유지 중 압력이 떨어졌으면 강하를 넣으십시오.</div>
      <NumField label="압력 강하 MPa" value={drop} onChange={setDrop} />
    </Modal>
  );
}

export function LeakDialog({ inspSeq, init, onClose, onDone }: {
  inspSeq: number; init: { leak: boolean | null; location: string; visual: boolean | null; drop: string }; onClose: () => void; onDone: (r: HydroRecord) => void;
}) {
  const [leak, setLeak] = useState<boolean | null>(init.leak);
  const [loc, setLoc] = useState(init.location);
  const [visual, setVisual] = useState<boolean | null>(init.visual ?? true);
  const [drop, setDrop] = useState(init.drop);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const problem = leakError(leak, loc, drop);
  const submit = async () => {
    if (problem || busy || leak === null) { setErr(problem); return; }
    setBusy(true); setErr("");
    try {
      onDone(await saveLeak(inspSeq, { leak_yn: leak, ...(leak ? { leak_location: loc.trim() } : {}), ...(visual !== null ? { visual_ok: visual } : {}), ...(drop.trim() ? { drop_mpa: drop.trim() } : {}) }));
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };
  const yn = (v: boolean | null) => (v === null ? "" : v ? "예" : "아니오");
  return (
    <Modal title="누설 확인" footer={<><BigButton onClick={onClose} disabled={busy}>닫기</BigButton><BigButton tone="primary" disabled={busy || !!problem} onClick={() => void submit()}>저장</BigButton></>}>
      <ErrorLine msg={err} />
      <div className="space-y-3">
        <Choice label="누설 있음★" items={[{ id: "아니오", label: "아니오" }, { id: "예", label: "예" }]} value={yn(leak) as "예" | "아니오" | ""} onPick={(x) => setLeak(x === "예")} />
        {leak && <TextField label="누설 위치★" value={loc} onChange={setLoc} />}
        <Choice label="검사 압력에서 육안 이상 없음" items={[{ id: "예", label: "예" }, { id: "아니오", label: "아니오" }]} value={yn(visual) as "예" | "아니오" | ""} onPick={(x) => setVisual(x === "예")} />
        <NumField label="압력 강하 MPa" value={drop} onChange={setDrop} />
        {problem && <div className="text-base text-slate-500">{problem}</div>}
      </div>
    </Modal>
  );
}
