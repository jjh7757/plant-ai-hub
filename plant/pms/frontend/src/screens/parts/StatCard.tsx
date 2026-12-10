// 숫자 카드: 값, 증감 화살표, 아래 줄 글자. 누를 수 있으면 버튼으로 그린다(Drill-Through).
import type { ReactNode } from "react";
import { cardText, deltaView, type Polarity } from "../../logic/dash";

const TONE: Record<string, string> = { good: "#2e7d4f", bad: "#b3261e", flat: "#5b6168", none: "#5b6168" };

export function StatCard({ label, value, sub, delta, polarity, onClick, disabled, hint, link }: {
  label: string; value: unknown; sub?: ReactNode; delta?: unknown; polarity?: Polarity;
  /** 있으면 누를 수 있다. `disabled`면 눌리지 않게 흐리게 그린다. */
  onClick?: () => void; disabled?: boolean; hint?: string;
  /** 카드 아래의 작은 바로가기(`납기 긴급 3건` 등). 카드 버튼 밖에 둔다. */
  link?: { label: string; onClick: () => void; disabled?: boolean };
}) {
  const d = deltaView(delta, polarity);
  const body = (
    <>
      <span className="text-ink-2">{label}</span>
      <span className="mt-0.5 flex items-baseline gap-1">
        <span className="text-[24px] font-semibold leading-[28px]" data-testid="card-value">{cardText(value)}</span>
        {d.arrow && <span style={{ color: TONE[d.tone] }} aria-label={d.tone === "bad" ? "나쁜 쪽 변화" : d.tone === "good" ? "좋은 쪽 변화" : "변화"}>{d.arrow}</span>}
      </span>
      {sub != null && sub !== "" && <span className="mt-0.5 text-[11px] text-ink-2">{sub}</span>}
    </>
  );
  const cls = "panel flex w-full flex-1 flex-col items-start px-3 py-2 text-left";
  const card = !onClick
    ? <div className={cls} title={hint}>{body}</div>
    : (
      <button className={`${cls} ${disabled ? "cursor-default opacity-60" : "hover:bg-accent-soft"}`} disabled={disabled} onClick={onClick} title={hint ?? (disabled ? "열 수 없는 화면입니다" : "눌러서 목록 보기")}>
        {body}
      </button>
    );
  return (
    <div className="flex min-w-[120px] flex-1 flex-col gap-0.5">
      {card}
      {link && <button className="btn" style={{ height: 20 }} disabled={link.disabled} onClick={link.onClick}>{link.label}</button>}
    </div>
  );
}
