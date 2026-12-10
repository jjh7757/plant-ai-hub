// 비파괴검사 패널(QI_NDE)이 여는 작은 창 둘: [검사 묶음 새로](5.4절 "검사 묶음") · [촬영 기록](5.4절 버튼).
// 패널 안의 지역 창이다(화면 ID가 따로 없다). 처리하면 `onDone`으로 패널에 알린다.
import { useRef, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import { Choice, ErrorLine, NumField, TextField } from "../pp/ui";
import { GaugeField } from "./GaugeField";
import { createBatch, saveShots, type NdeBatch, type NdeJointRow, type NdeMethod, type NdeTarget } from "./inspApi";
import { batchError, buildBatchBody, buildShotRow, jointKey, revText, shotError, todayOf, type GaugeEntry } from "./inspLogic";
import { errMsg, fileToB64, type FileB64 } from "./qiApi";

const MEDIA = ["디지털(CR·DR)", "필름", "전자기록(UT)"];

export function NewBatchDialog({ woSeq, methods, targets, onClose, onDone }: {
  woSeq: number; methods: NdeMethod[]; targets: NdeTarget[]; onClose: () => void; onDone: (b: NdeBatch) => void;
}) {
  const [method, setMethod] = useState<number | null>(methods[0]?.insp_item_seq ?? null);
  const [picked, setPicked] = useState<string[]>([]);
  const [all, setAll] = useState(false);
  const [std, setStd] = useState("");
  const [tech, setTech] = useState("");
  const [gauge, setGauge] = useState<GaugeEntry[]>([]);
  const [media, setMedia] = useState(MEDIA[0]);
  const [extent, setExtent] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const list = targets.filter((t) => t.insp_item_seq === method);
  const problem = batchError({ methodSeq: method, picked: picked.length, all, extent });
  const toggle = (k: string) => setPicked((p) => (p.includes(k) ? p.filter((x) => x !== k) : [...p, k]));

  const submit = async () => {
    if (problem || busy || !method) { setErr(problem); return; }
    setBusy(true); setErr("");
    try {
      const b = await createBatch(buildBatchBody({ woSeq, methodSeq: method, targets: list, picked, all, std_text: std, technique: tech, gauge_no: gauge[0]?.gauge_no ?? "", media_kind: media, extent }));
      onDone(b);
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  return (
    <Modal title="검사 묶음 새로" wide footer={<>
      {problem && <span className="mr-auto self-center text-base text-slate-500">{problem}</span>}
      <BigButton onClick={onClose} disabled={busy}>닫기</BigButton>
      <BigButton tone="primary" disabled={busy || !!problem} onClick={() => void submit()}>만들기</BigButton>
    </>}>
      <ErrorLine msg={err} />
      <div className="space-y-4">
        <Choice label="방법★" items={methods.map((m) => ({ id: String(m.insp_item_seq), label: m.insp_item_name }))} value={method ? String(method) : ""} onPick={(v) => { setMethod(Number(v)); setPicked([]); setAll(false); }} />
        <div>
          <div className="mb-1 flex items-center gap-3 text-base font-semibold text-slate-600">
            <span>대상 이음★ — {all ? `전체 ${list.length}` : `${picked.length}/${list.length} 고름`}</span>
            <BigButton className="min-h-12 text-base" disabled={list.length === 0} tone={all ? "primary" : "neutral"} onClick={() => { setAll(!all); setPicked([]); }}>모두</BigButton>
          </div>
          {list.length === 0 ? <div className="text-slate-500">이 방법으로 검사할 이음이 없습니다(용접이 끝나고 요구가 대기·보류인 이음).</div> : (
            <div className="flex max-h-56 flex-wrap gap-2 overflow-y-auto">
              {list.map((t) => (
                <BigButton key={jointKey(t)} className="min-h-12 text-lg" disabled={all} tone={all || picked.includes(jointKey(t)) ? "primary" : "neutral"} onClick={() => toggle(jointKey(t))}>
                  {t.joint_no} {revText(t.repair_rev)}{t.stage_name ? ` ${t.stage_name}` : ""}
                </BigButton>
              ))}
            </div>
          )}
        </div>
        <TextField label="절차서" value={std} onChange={setStd} placeholder="예: IS-P70-001 Rev.3" />
        <TextField label="기법" value={tech} onChange={setTech} placeholder="예: X선 이중벽 단일 영상" />
        <GaugeField label="장비 계측기★(QR)" gauges={gauge} onChange={setGauge} date={todayOf()} single />
        <Choice label="기록매체★" items={MEDIA.map((m) => ({ id: m, label: m }))} value={media} onPick={setMedia} />
        <NumField label="범위 %" value={extent} onChange={setExtent} />
      </div>
    </Modal>
  );
}

interface ShotDraft { media_no: string; media_cnt: string; files: FileB64[] }

export function ShotDialog({ batchSeq, joints, onClose, onDone }: { batchSeq: number; joints: NdeJointRow[]; onClose: () => void; onDone: (b: NdeBatch) => void }) {
  const nowLocal = () => { const d = new Date(Date.now() - new Date().getTimezoneOffset() * 60000); return d.toISOString().slice(0, 16); };
  const [rows, setRows] = useState<Record<string, ShotDraft>>(() => Object.fromEntries(joints.map((j) => [jointKey(j), { media_no: j.media_no ?? "", media_cnt: j.media_cnt ? String(j.media_cnt) : "", files: [] }])));
  const [at, setAt] = useState(nowLocal());
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const [fileFor, setFileFor] = useState<string | null>(null);
  const set = (k: string, p: Partial<ShotDraft>) => setRows((c) => ({ ...c, [k]: { ...c[k], ...p } }));
  const filled = joints.filter((j) => rows[jointKey(j)].media_no.trim());

  const onFiles = async (list: FileList | null) => {
    if (!list || !fileFor) return;
    try { const add = await Promise.all(Array.from(list).map(fileToB64)); set(fileFor, { files: [...rows[fileFor].files, ...add] }); } catch { setErr("영상을 읽지 못했습니다."); }
  };
  const submit = async () => {
    if (filled.length === 0) { setErr(shotError("")); return; }
    setBusy(true); setErr("");
    try {
      const b = await saveShots(batchSeq, filled.map((j) => {
        const r = rows[jointKey(j)];
        const row = buildShotRow(j, { media_no: r.media_no, media_cnt: r.media_cnt, shot_at: at });
        if (r.files.length) row.files = r.files;
        return row;
      }));
      onDone(b);
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };

  return (
    <Modal title="촬영 기록" wide footer={<>
      <BigButton onClick={onClose} disabled={busy}>닫기</BigButton>
      <BigButton tone="primary" disabled={busy || filled.length === 0} onClick={() => void submit()}>저장 ({filled.length})</BigButton>
    </>}>
      <ErrorLine msg={err} />
      <div className="mb-3 flex flex-wrap items-end gap-3">
        <label className="block"><span className="mb-1 block text-base font-semibold text-slate-600">촬영 일시</span>
          <input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} className="h-14 rounded-lg border-2 border-slate-400 bg-white px-3 text-xl" /></label>
        <span className="text-base text-slate-500">필름·영상 번호를 넣은 이음만 저장합니다. 디지털 영상은 이음마다 첨부합니다.</span>
      </div>
      <input ref={fileRef} type="file" accept="image/*" multiple className="hidden" onChange={(e) => { void onFiles(e.target.files); e.target.value = ""; }} />
      <div className="space-y-2">
        {joints.map((j) => {
          const k = jointKey(j);
          const r = rows[k];
          return (
            <div key={k} className="flex flex-wrap items-end gap-3 rounded border border-slate-300 p-2">
              <div className="w-44 text-lg font-semibold">{j.joint_no} {revText(j.repair_rev)}<div className="text-sm font-normal text-slate-500">{j.stage_name ?? ""}</div></div>
              <TextField className="min-w-56 flex-1" label="필름·영상 번호★ (쉼표로 여러 장)" value={r.media_no} onChange={(v) => set(k, { media_no: v })} />
              <NumField label="장수" value={r.media_cnt} onChange={(v) => set(k, { media_cnt: v.replace(/\..*/, "") })} />
              <BigButton className="min-h-14" onClick={() => { setFileFor(k); fileRef.current?.click(); }}>영상 첨부{r.files.length ? ` (${r.files.length})` : j.files ? ` · 기존 ${j.files}` : ""}</BigButton>
            </div>
          );
        })}
      </div>
    </Modal>
  );
}
