// 이름표 + 입력 칸 한 줄. 좁은 화면에서는 위아래로 쌓인다. 필수(★)는 `required`.
import type { ReactNode } from "react";

export function FormRow({ label, required, hint, children }: { label: string; required?: boolean; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="mb-2 flex flex-col gap-1 sm:flex-row sm:items-start sm:gap-3">
      <span className={`lbl sm:w-[130px] sm:shrink-0 sm:pt-[3px] ${required ? "req" : ""}`}>{label}</span>
      <span className="min-w-0 flex-1">{children}{hint && <span className="mt-1 block text-[12px] text-ink-2">{hint}</span>}</span>
    </label>
  );
}
