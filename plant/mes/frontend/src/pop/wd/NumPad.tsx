// 소수를 넣는 숫자 키패드(수량·온도·시간용). 공용 Keypad는 정수만 받아서 용접재료 창이 따로 둔다.
import { BigButton } from "../BigButton";

export function NumPad({ value, onChange, maxLength = 10 }: { value: string; onChange: (v: string) => void; maxLength?: number }) {
  const push = (c: string) => {
    if (value.length >= maxLength) return;
    if (c === ".") {
      if (value.includes(".")) return;
      onChange(value === "" ? "0." : `${value}.`);
      return;
    }
    onChange(value === "0" ? c : value + c);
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
