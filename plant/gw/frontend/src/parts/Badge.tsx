// 작은 이름표. 사원 줄의 `외부`·`근무`·`휴직`, 상태 표시 등에 쓴다.
import type { ReactNode } from "react";

export type BadgeTone = "neutral" | "info" | "ok" | "warn" | "danger";

const TONE: Record<BadgeTone, string> = {
  neutral: "bg-head text-ink-2 border-line",
  info: "bg-accent-soft text-accent border-[#b9cde0]",
  ok: "bg-[#e3f3e8] text-[#1b7f3b] border-[#b7dcc3]",
  warn: "bg-warn-soft text-[#8a5a00] border-[#ecd9a0]",
  danger: "bg-danger-soft text-danger border-[#f0b9b4]",
};

export function Badge({ tone = "neutral", children, title }: { tone?: BadgeTone; children: ReactNode; title?: string }) {
  return (
    <span title={title} className={`inline-block whitespace-nowrap rounded-sm border px-1.5 text-[11px] leading-[16px] ${TONE[tone]}`}>
      {children}
    </span>
  );
}
