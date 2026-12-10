import { BigButton } from "./BigButton";

interface Props {
  value: string;
  onChange: (v: string) => void;
  maxLength?: number;
  /** 입력을 점으로 가린다(PIN) */
  mask?: boolean;
  /** [입력] 키를 눌렀을 때 */
  onEnter?: () => void;
  /** 입력 칸 위에 붙이는 이름 */
  label?: string;
  disabled?: boolean;
}

/** 숫자 키패드. 0~9, 지움(한 자), 전부 지움. 화면 키보드가 필요한 입력은 TextKeys를 쓴다. */
export function Keypad({ value, onChange, maxLength = 6, mask = false, onEnter, label, disabled }: Props) {
  const push = (d: string) => { if (!disabled && value.length < maxLength) onChange(value + d); };
  const shown = mask ? "●".repeat(value.length) : value;
  return (
    <div className="w-full max-w-sm">
      {label && <div className="mb-1 text-base font-semibold text-slate-600">{label}</div>}
      <div
        aria-label={label}
        className="mb-3 flex h-16 items-center justify-center rounded-lg border-2 border-slate-400 bg-white text-3xl tracking-[0.4em]"
      >
        {shown}
      </div>
      <div className="grid grid-cols-3 gap-2">
        {["1", "2", "3", "4", "5", "6", "7", "8", "9"].map((d) => (
          <BigButton key={d} className="h-16 text-3xl" disabled={disabled} onClick={() => push(d)}>{d}</BigButton>
        ))}
        <BigButton tone="ghost" className="h-16 text-lg" disabled={disabled} onClick={() => onChange("")}>전부 지움</BigButton>
        <BigButton className="h-16 text-3xl" disabled={disabled} onClick={() => push("0")}>0</BigButton>
        <BigButton tone="ghost" className="h-16 text-lg" disabled={disabled} onClick={() => onChange(value.slice(0, -1))}>지움</BigButton>
      </div>
      {onEnter && (
        <BigButton tone="primary" className="mt-2 h-16 w-full" disabled={disabled || value.length === 0} onClick={onEnter}>확인</BigButton>
      )}
    </div>
  );
}

const ROWS = ["1234567890", "QWERTYUIOP", "ASDFGHJKL", "ZXCVBNM"];

/** 화면 키보드(영문 대문자·숫자). 등록 코드처럼 문자가 섞인 입력에 쓴다. */
export function TextKeys({ value, onChange, maxLength = 20, disabled }: { value: string; onChange: (v: string) => void; maxLength?: number; disabled?: boolean }) {
  const push = (c: string) => { if (!disabled && value.length < maxLength) onChange(value + c); };
  return (
    <div className="w-full max-w-2xl space-y-2">
      {ROWS.map((row, i) => (
        <div key={row} className="flex justify-center gap-2">
          {row.split("").map((c) => (
            <BigButton key={c} className="h-14 w-14 px-0 text-2xl" disabled={disabled} onClick={() => push(c)}>{c}</BigButton>
          ))}
          {i === ROWS.length - 1 && (
            <BigButton tone="ghost" className="h-14 px-4 text-lg" disabled={disabled} onClick={() => onChange(value.slice(0, -1))}>지움</BigButton>
          )}
        </div>
      ))}
    </div>
  );
}
