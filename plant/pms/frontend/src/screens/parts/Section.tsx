// 대시보드 구역의 공통 틀: 제목 줄(+탭·오른쪽 글자)과 본문, "자료 없음" 표시, 작은 배지.
import type { ReactNode } from "react";

export function Section({ title, note, tabs, tab, onTab, right, className, children }: {
  title: string; note?: ReactNode; tabs?: { id: string; label: string }[]; tab?: string; onTab?: (id: string) => void; right?: ReactNode;
  className?: string; children: ReactNode;
}) {
  return (
    <section className={`panel flex min-w-0 flex-col ${className ?? ""}`} aria-label={title}>
      <header className="flex shrink-0 items-center gap-2 border-b border-line-soft bg-head px-2 py-1">
        <h3 className="font-semibold">{title}</h3>
        {tabs && (
          <span className="flex gap-0.5" role="tablist">
            {tabs.map((t) => (
              <button key={t.id} role="tab" aria-selected={t.id === tab} className={`btn ${t.id === tab ? "btn-primary" : ""}`} style={{ height: 20, padding: "0 7px" }} onClick={() => onTab?.(t.id)}>{t.label}</button>
            ))}
          </span>
        )}
        {note && <span className="text-[11px] text-ink-2">{note}</span>}
        <span className="flex-1" />
        {right}
      </header>
      <div className="min-w-0 flex-1 p-2">{children}</div>
    </section>
  );
}

export const Empty = ({ text = "자료 없음" }: { text?: string }) => <div className="py-4 text-center text-ink-2" role="status">{text}</div>;

const BADGE: Record<string, string> = {
  red: "#b3261e", orange: "#c77700", yellow: "#8a6d00", green: "#2e7d4f", blue: "#2c5f8e", gray: "#5b6168",
};
const BADGE_BG: Record<string, string> = {
  red: "#fdecea", orange: "#fdf0dc", yellow: "#fff6dd", green: "#e3f0e6", blue: "#e6eef6", gray: "#eef0f2",
};
export function Badge({ tone = "gray", children, title }: { tone?: keyof typeof BADGE; children: ReactNode; title?: string }) {
  return <span title={title} className="inline-block whitespace-nowrap border px-1 text-[11px] leading-[16px]" style={{ color: BADGE[tone], background: BADGE_BG[tone], borderColor: BADGE[tone] }}>{children}</span>;
}
