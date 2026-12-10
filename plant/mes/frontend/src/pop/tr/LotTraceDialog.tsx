// P06-01 LOT-추적 창 (06 5.17절). 머리 띠의 [LOT-추적] 버튼이 연다.
//  위: 스캔 칸(QR·바코드 스캐너가 글자를 보내면 Enter) 또는 화면 키보드로 번호 입력, 아래: 결과 카드(번호·상태만. 파일 열기·관리 화면 이동은 없다).
//  버튼: [조회] [다시 읽기] [닫기]. 읽기는 색인이 아니라 원본 처리 한 건이다(서버 규칙). 오류는 서버의 message를 그대로 보인다.
import { useCallback, useEffect, useRef, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import type { PopDialogProps } from "../panels";
import { HeatKeys } from "../mt/NumPad";
import { errMsg, lookup, type LookupResp } from "./trApi";
import { MAX_CODE_LEN, cardRows, cardTitle, normalizeCode, type CardRow } from "./trLogic";

const TONE_CLS: Record<NonNullable<CardRow["tone"]>, string> = { bad: "font-bold text-red-700", warn: "font-semibold text-amber-700", ok: "font-semibold text-emerald-700" };

export function LotTraceDialog({ onClose }: PopDialogProps) {
  const [code, setCode] = useState("");
  const [last, setLast] = useState<string | null>(null);
  const [result, setResult] = useState<LookupResp | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const seq = useRef(0);
  const inputRef = useRef<HTMLInputElement>(null);
  useEffect(() => { inputRef.current?.focus(); }, []);

  const run = useCallback(async (raw: string) => {
    const c = normalizeCode(raw);
    if (!c) return;
    if (c.length > MAX_CODE_LEN) { setErr(`번호는 ${MAX_CODE_LEN}자까지입니다.`); return; }
    const my = ++seq.current;
    setBusy(true); setErr("");
    try {
      const r = await lookup(c);
      if (my !== seq.current) return;
      setResult(r); setLast(c); setCode("");
    } catch (e) {
      if (my !== seq.current) return;
      setResult(null); setLast(c); setErr(errMsg(e));
    } finally {
      if (my === seq.current) { setBusy(false); inputRef.current?.focus(); }
    }
  }, []);

  const rows = result ? cardRows(result) : [];

  return (
    <Modal title="LOT-추적" wide footer={<BigButton onClick={onClose}>닫기</BigButton>}>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <input
          ref={inputRef}
          value={code}
          onChange={(e) => setCode(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") void run(code); }}
          maxLength={MAX_CODE_LEN}
          placeholder="QR·바코드를 읽거나 번호를 넣으세요"
          aria-label="QR·번호 입력"
          autoComplete="off"
          className="h-14 min-w-72 flex-1 rounded-lg border-2 border-slate-400 px-3 text-2xl"
        />
        <BigButton tone="primary" disabled={busy || !code.trim()} onClick={() => void run(code)}>조회</BigButton>
        <BigButton disabled={busy || !last} onClick={() => last && void run(last)}>다시 읽기</BigButton>
      </div>
      <div className="mb-3 flex justify-center">
        <HeatKeys
          onKey={(c) => setCode((v) => (v.length < MAX_CODE_LEN ? v + c : v))}
          onBack={() => setCode((v) => v.slice(0, -1))}
          onClear={() => setCode("")}
        />
      </div>

      {err && <div role="alert" className="mb-3 rounded bg-red-50 px-4 py-3 text-xl text-red-700">{err}</div>}
      {busy && <div className="mb-3 text-slate-500">읽는 중…</div>}

      {result && (
        <section aria-label="결과 카드" className="rounded-lg border-2 border-slate-300">
          <div className="border-b border-slate-300 bg-slate-100 px-4 py-2 text-2xl font-bold">{cardTitle(result)}</div>
          <dl className="grid grid-cols-[11rem_1fr] gap-x-4 gap-y-2 px-4 py-3">
            {rows.map((r) => (
              <div key={r.label} className="contents">
                <dt className="text-lg font-semibold text-slate-600">{r.label}</dt>
                <dd className={`break-all text-xl ${r.tone ? TONE_CLS[r.tone] : ""}`}>{r.value}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}
    </Modal>
  );
}
