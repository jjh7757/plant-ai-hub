// 03 화면들이 같이 쓰는 작은 부품: 예·아니오 확인 창, 반장 확인 창(사번 + PIN), 오류 줄, 글 입력 칸.
import { useCallback, useRef, useState, type ReactNode } from "react";
import { BigButton } from "../BigButton";
import { Keypad } from "../Keypad";
import { HeatKeys, NumPad } from "../mt/NumPad";
import { Modal } from "../Modal";
import { useDefectTypes } from "./codesStore";
import { errMsg, foremanConfirm } from "./ppApi";

/** 서버가 준 문구를 그대로 보이는 오류 줄 */
export function ErrorLine({ msg }: { msg: string }) {
  return msg ? <div role="alert" className="rounded bg-red-50 px-3 py-2 text-lg font-semibold text-red-700">{msg}</div> : null;
}
export function InfoLine({ msg }: { msg: string }) {
  return msg ? <div role="status" className="rounded bg-emerald-50 px-3 py-2 text-lg text-emerald-800">{msg}</div> : null;
}

/** 화면 키보드 없이 단말의 입력기를 쓰는 글 입력 칸(한글 사유·메모용) */
export function TextField({ label, value, onChange, placeholder, className = "" }: { label?: string; value: string; onChange: (v: string) => void; placeholder?: string; className?: string }) {
  return (
    <label className={`block ${className}`}>
      {label && <span className="mb-1 block text-base font-semibold text-slate-600">{label}</span>}
      <input
        type="text"
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
        className="h-14 w-full rounded-lg border-2 border-slate-400 bg-white px-3 text-xl"
        style={{ userSelect: "text" }}
      />
    </label>
  );
}

/** 큰 선택 버튼 줄. 고른 것이 진하다 */
export function Choice<T extends string>({ items, value, onPick, label }: { items: { id: T; label: string }[]; value: T | ""; onPick: (v: T) => void; label?: string }) {
  return (
    <div>
      {label && <div className="mb-1 text-base font-semibold text-slate-600">{label}</div>}
      <div className="flex flex-wrap gap-2">
        {items.map((i) => (
          <BigButton key={i.id} tone={i.id === value ? "primary" : "neutral"} onClick={() => onPick(i.id)}>{i.label}</BigButton>
        ))}
      </div>
    </div>
  );
}

export const Th = ({ children, className = "" }: { children?: ReactNode; className?: string }) => (
  <th className={`border-b border-slate-300 bg-slate-100 px-2 py-1 text-left text-base font-semibold text-slate-700 ${className}`}>{children}</th>
);
export const Td = ({ children, className = "" }: { children?: ReactNode; className?: string }) => (
  <td className={`border-b border-slate-200 px-2 py-1 text-lg ${className}`}>{children}</td>
);

// ---------------------------------------------------------------- 예·아니오 확인

interface ConfirmState { message: string; yes: string; no: string; resolve: (v: boolean) => void }

/** `const [confirm, node] = useConfirm()` — `await confirm("…")`이 참이면 예. node를 화면 어딘가에 둔다 */
export function useConfirm(): [(message: string, yes?: string, no?: string) => Promise<boolean>, ReactNode] {
  const [st, setSt] = useState<ConfirmState | null>(null);
  const ask = useCallback((message: string, yes = "예", no = "아니오") => new Promise<boolean>((resolve) => setSt({ message, yes, no, resolve })), []);
  const done = (v: boolean) => { st?.resolve(v); setSt(null); };
  const node = st ? (
    <Modal
      title="확인"
      footer={<><BigButton onClick={() => done(false)}>{st.no}</BigButton><BigButton tone="primary" onClick={() => done(true)}>{st.yes}</BigButton></>}
    >
      <div className="whitespace-pre-line">{st.message}</div>
    </Modal>
  ) : null;
  return [ask, node];
}

// ---------------------------------------------------------------- 반장 확인

interface ForemanState { funcCd: string; ref: string; title: string; resolve: (t: string | null) => void }

/**
 * 반장 확인 창: 사번 + PIN → `POST /auth/foreman-confirm` → 확인 토큰.
 * `ask(func_cd, ref)`가 토큰을 돌려주고 취소하면 null이다. 토큰은 같은 요청에 `confirm_token`으로 싣는다(4.0절 `need_foreman`).
 */
export function useForeman(): [(funcCd: string, ref: string, title?: string) => Promise<string | null>, ReactNode] {
  const [st, setSt] = useState<ForemanState | null>(null);
  const [step, setStep] = useState<"emp" | "pin">("emp");
  const [emp, setEmp] = useState("");
  const [pin, setPin] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const closing = useRef(false);

  const ask = useCallback((funcCd: string, ref: string, title = "반장 확인") => new Promise<string | null>((resolve) => {
    closing.current = false;
    setEmp(""); setPin(""); setErr(""); setStep("emp"); setBusy(false);
    setSt({ funcCd, ref, title, resolve });
  }), []);

  const finish = (t: string | null) => { if (closing.current) return; closing.current = true; st?.resolve(t); setSt(null); };

  const submit = async () => {
    if (!st || busy) return;
    setBusy(true); setErr("");
    try {
      const r = await foremanConfirm({ emp_no: emp.trim(), pin, func_cd: st.funcCd, ref: st.ref });
      if (r.ok && r.confirm_token) { finish(r.confirm_token); return; }
      setErr(r.reason || "확인하지 못했습니다."); setPin(""); setStep("pin");
    } catch (e) { setErr(errMsg(e)); setPin(""); }
    finally { setBusy(false); }
  };

  const node = st ? (
    <Modal title={st.title} footer={<BigButton onClick={() => finish(null)} disabled={busy}>취소</BigButton>}>
      <div className="flex flex-col items-center gap-3">
        <div className="text-lg text-slate-600">{step === "emp" ? "확인하는 사람(반장·검사원)의 사번을 넣으십시오." : `사번 ${emp} — PIN을 넣으십시오.`}</div>
        <ErrorLine msg={err} />
        {step === "emp"
          ? <Keypad label="사번" value={emp} onChange={setEmp} maxLength={12} onEnter={() => setStep("pin")} />
          : <Keypad label="PIN" value={pin} onChange={setPin} mask maxLength={8} onEnter={() => void submit()} disabled={busy} />}
        {step === "pin" && <BigButton tone="ghost" onClick={() => { setStep("emp"); setPin(""); setErr(""); }}>사번 다시 넣기</BigButton>}
      </div>
    </Modal>
  ) : null;
  return [ask, node];
}

// ---------------------------------------------------------------- 코드·수량 입력 창

/** ERP 불량유형을 목록에서 고르는 창(`GET defect-types`, `proc`이 있으면 그 공정의 것이 앞). 목록을 읽지 못했거나 비었으면 코드를 키로 넣는다. */
export function DefectDialog({ value, proc, onClose, onDone }: { value: string; proc?: string | null; onClose: () => void; onDone: (v: string) => void }) {
  const [v, setV] = useState(value);
  const rows = useDefectTypes(proc);
  const hasList = !!rows && rows.length > 0;
  return (
    <Modal title="불량코드" wide footer={<><BigButton onClick={onClose}>닫기</BigButton><BigButton tone="primary" disabled={!v.trim()} onClick={() => onDone(v.trim())}>확인</BigButton></>}>
      {hasList ? (
        <>
          <div className="mb-3 text-base text-slate-600">불량유형을 고르십시오.{v ? ` 고른 것: ${v}` : ""}</div>
          <div className="flex max-h-96 flex-wrap gap-2 overflow-y-auto">
            {rows!.map((d) => (
              <BigButton key={d.defect_type_cd} tone={d.defect_type_cd === v ? "primary" : "neutral"} onClick={() => setV(d.defect_type_cd)}>
                {d.defect_type_name}<span className="ml-1 text-sm opacity-70">{d.defect_type_cd}</span>
              </BigButton>
            ))}
          </div>
        </>
      ) : (
        <>
          <div className="mb-3 text-base text-slate-600">불량유형 목록을 읽지 못했습니다. ERP 불량유형 코드를 넣으십시오.</div>
          <div className="mb-3 flex h-16 items-center justify-center rounded-lg border-2 border-slate-400 text-3xl tracking-widest">{v}</div>
          <div className="flex justify-center"><HeatKeys onKey={(c) => setV((x) => x + c)} onBack={() => setV((x) => x.slice(0, -1))} onClear={() => setV("")} /></div>
        </>
      )}
    </Modal>
  );
}

/** 눌러서 키패드 창을 여는 수량 칸 */
export function NumField({ label, value, onChange, disabled }: { label: string; value: string; onChange: (v: string) => void; disabled?: boolean }) {
  const [open, setOpen] = useState(false);
  const [v, setV] = useState(value);
  return (
    <>
      <button type="button" disabled={disabled} onClick={() => { setV(value); setOpen(true); }} className="h-14 min-w-32 rounded-lg border-2 border-slate-400 bg-white px-3 text-left text-xl disabled:bg-slate-100">
        <span className="text-base text-slate-500">{label} </span><b>{value || "0"}</b>
      </button>
      {open && (
        <Modal title={label} footer={<><BigButton onClick={() => setOpen(false)}>닫기</BigButton><BigButton tone="primary" onClick={() => { onChange(v); setOpen(false); }}>확인</BigButton></>}>
          <div className="mb-3 flex h-16 items-center justify-center rounded-lg border-2 border-slate-400 text-3xl">{v || "0"}</div>
          <div className="flex justify-center"><NumPad value={v} onChange={setV} /></div>
        </Modal>
      )}
    </>
  );
}
