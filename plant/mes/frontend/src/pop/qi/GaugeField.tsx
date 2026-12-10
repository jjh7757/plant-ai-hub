// 계측기 번호 읽기 칸 — 자주·순회검사(P05-03)·비파괴 장비(P05-04)·수압 압력계(P05-06)가 같이 쓴다.
// 번호는 QR 리더가 키보드처럼 넣거나 화면 키보드로 넣는다. 넣으면 `GET /cl/gauges/{번호}/valid`로 그날 유효 여부를 받아 줄에 보인다(백엔드-약속 5.5절).
import { useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import { HeatKeys } from "../mt/NumPad";
import { ErrorLine } from "../pp/ui";
import { getGaugeValid } from "./inspApi";
import { addGauge, gaugeText, normGaugeNo, type GaugeEntry } from "./inspLogic";
import { errMsg } from "./qiApi";

export function GaugeField({ label, gauges, onChange, date, single, disabled, roleLabel }: {
  label: string; gauges: GaugeEntry[]; onChange: (g: GaugeEntry[]) => void; date?: string;
  /** 하나만 받는 칸(비파괴 장비) */
  single?: boolean; disabled?: boolean;
  /** 사용 역할 글 머리 — "압력계"면 "압력계 1", "압력계 2" */
  roleLabel?: string;
}) {
  const [open, setOpen] = useState(false);
  const [no, setNo] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const add = async () => {
    const n = normGaugeNo(no);
    if (!n || busy) return;
    setBusy(true); setErr("");
    try {
      const info = await getGaugeValid(n, date);
      const entry: GaugeEntry = { gauge_no: n, info };
      const next = single ? [entry] : addGauge(gauges, entry);
      onChange(roleLabel ? next.map((g, i) => ({ ...g, use_role: `${roleLabel} ${i + 1}` })) : next);
      setOpen(false); setNo("");
    } catch (e) { setErr(errMsg(e, "계측기를 확인하지 못했습니다.")); } finally { setBusy(false); }
  };
  const remove = (n: string) => {
    const next = gauges.filter((g) => g.gauge_no !== n);
    onChange(roleLabel ? next.map((g, i) => ({ ...g, use_role: `${roleLabel} ${i + 1}` })) : next);
  };

  return (
    <div>
      <div className="mb-1 text-base font-semibold text-slate-600">{label}</div>
      <div className="flex flex-wrap items-center gap-2">
        {gauges.map((g) => {
          const bad = !!g.info && !g.info.valid;
          return (
            <span key={g.gauge_no} className={`inline-flex items-center gap-2 rounded-lg border-2 px-3 py-1 text-lg ${bad ? "border-red-400 bg-red-50 text-red-800" : g.info ? "border-emerald-400 bg-emerald-50" : "border-slate-300"}`}>
              <b>{g.gauge_no}</b>
              {g.info?.gauge_name && <span className="text-sm text-slate-500">{g.info.gauge_name}</span>}
              <span className={`text-base ${bad ? "font-semibold" : ""}`}>{gaugeText(g)}</span>
              {!disabled && <button type="button" aria-label={`${g.gauge_no} 빼기`} className="min-h-10 min-w-10 text-xl font-bold text-red-700" onClick={() => remove(g.gauge_no)}>×</button>}
            </span>
          );
        })}
        {!disabled && <BigButton className="min-h-12 text-lg" onClick={() => { setNo(""); setErr(""); setOpen(true); }}>{single && gauges.length ? "다른 계측기" : "계측기 읽기"}</BigButton>}
        {gauges.length === 0 && <span className="text-base text-slate-400">없음</span>}
      </div>
      {open && (
        <Modal title={label} footer={<><BigButton onClick={() => setOpen(false)} disabled={busy}>닫기</BigButton><BigButton tone="primary" disabled={busy || !no.trim()} onClick={() => void add()}>확인</BigButton></>}>
          <ErrorLine msg={err} />
          <div className="mb-2 text-base text-slate-600">계측기 QR을 읽거나 번호를 넣으십시오.</div>
          <input
            autoFocus value={no} onChange={(e) => setNo(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") void add(); }}
            className="mb-3 h-16 w-full rounded-lg border-2 border-slate-400 px-3 text-3xl" style={{ userSelect: "text" }} aria-label="계측기 번호"
          />
          <div className="flex justify-center"><HeatKeys onKey={(c) => setNo((x) => x + c)} onBack={() => setNo((x) => x.slice(0, -1))} onClear={() => setNo("")} /></div>
        </Modal>
      )}
    </div>
  );
}
