import type { ButtonHTMLAttributes } from "react";

type Tone = "primary" | "neutral" | "danger" | "ghost";
const TONE: Record<Tone, string> = {
  primary: "bg-sky-700 text-white active:bg-sky-900 disabled:bg-slate-300",
  neutral: "bg-white text-slate-800 border border-slate-400 active:bg-slate-200 disabled:text-slate-400",
  danger: "bg-red-700 text-white active:bg-red-900 disabled:bg-slate-300",
  ghost: "bg-transparent text-slate-700 active:bg-slate-200 disabled:text-slate-400",
};

/** 터치용 큰 버튼. 최소 높이 56px. */
export function BigButton({ tone = "neutral", className = "", ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { tone?: Tone }) {
  return (
    <button
      type="button"
      {...rest}
      className={`min-h-14 min-w-14 rounded-lg px-5 text-xl font-semibold disabled:cursor-not-allowed ${TONE[tone]} ${className}`}
    />
  );
}
