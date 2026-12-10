// 소수를 넣는 숫자 키패드(수량용). 공용 Keypad는 정수만 받는다.
import { BigButton } from "../BigButton";

export function NumPad({ value, onChange, maxLength = 12 }: { value: string; onChange: (v: string) => void; maxLength?: number }) {
  const push = (c: string) => {
    if (value.length >= maxLength) return;
    if (c === "." && (value.includes(".") || value === "")) { if (value === "") onChange("0."); return; }
    onChange(value + c);
  };
  return (
    <div className="grid w-full max-w-xs grid-cols-3 gap-2">
      {["1", "2", "3", "4", "5", "6", "7", "8", "9"].map((d) => (
        <BigButton key={d} className="h-16 text-3xl" onClick={() => push(d)}>{d}</BigButton>
      ))}
      <BigButton className="h-16 text-3xl" onClick={() => push(".")}>.</BigButton>
      <BigButton className="h-16 text-3xl" onClick={() => push("0")}>0</BigButton>
      <BigButton tone="ghost" className="h-16 text-lg" onClick={() => onChange(value.slice(0, -1))}>지움</BigButton>
    </div>
  );
}

/** 용해번호·Lot처럼 영문·숫자·`-`가 섞인 글을 넣는 화면 키보드 */
const ROWS = ["1234567890", "QWERTYUIOP", "ASDFGHJKL-", "ZXCVBNM./"];

export function HeatKeys({ onKey, onBack, onClear }: { onKey: (c: string) => void; onBack: () => void; onClear: () => void }) {
  return (
    <div className="w-full max-w-2xl space-y-2">
      {ROWS.map((row, i) => (
        <div key={row} className="flex justify-center gap-2">
          {row.split("").map((c) => (
            <BigButton key={c} className="h-14 w-14 px-0 text-2xl" onClick={() => onKey(c)}>{c}</BigButton>
          ))}
          {i === ROWS.length - 1 && (
            <>
              <BigButton tone="ghost" className="h-14 shrink-0 whitespace-nowrap px-4 text-lg" onClick={onBack}>지움</BigButton>
              <BigButton tone="ghost" className="h-14 shrink-0 whitespace-nowrap px-4 text-lg" onClick={onClear}>전부 지움</BigButton>
            </>
          )}
        </div>
      ))}
    </div>
  );
}
