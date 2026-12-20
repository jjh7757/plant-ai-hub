// 경보 조사 화면(범위 클래스 `.cs`)의 부품: 알림 상자, 접고 펴는 칸, 번호 붙은 조치 머리. 값은 cloudscape-theme.css, 모양은 cloudscape.css(설계 29번).
import type { ReactNode } from "react";

export type Tone = "info" | "success" | "warning" | "error";

const ICON: Record<Tone, ReactNode> = {
  info: <><circle cx="8" cy="8" r="6.5" /><path d="M8 7.2v4M8 4.8v.1" /></>,
  success: <><circle cx="8" cy="8" r="6.5" /><path d="M5 8.2l2.1 2.1L11 6" /></>,
  warning: <path d="M8 2l6.3 11H1.7zM8 6.4v3.2M8 11.4v.1" />,
  error: <><circle cx="8" cy="8" r="6.5" /><path d="M5.8 5.8l4.4 4.4M10.2 5.8l-4.4 4.4" /></>,
};
export const ToneIcon = ({ tone }: { tone: Tone }) => <svg className="cs-ico" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">{ICON[tone]}</svg>;

/** 알림 상자(Cloudscape Alert의 색과 모양). `tone`이 오류·경고면 읽어 주는 도구가 바로 알린다. */
export function Flash({ tone, children, className }: { tone: Tone; children: ReactNode; className?: string }) {
  return <div className={`cs-flash ${tone} ${className ?? ""}`} role={tone === "error" || tone === "warning" ? "alert" : "note"}><ToneIcon tone={tone} /><div className="min-w-0">{children}</div></div>;
}

/** 개수 표시: 테두리 있는 작은 동그라미. */
export const Count = ({ n }: { n: number }) => <span className="cs-count" aria-label={`${n}개`}>{n}</span>;

/** 상태 띠: 옅은 색이 가로로 번지는 채운 띠. 굵은 상태 글과 보통 굵기 뒷글. 완료는 연두, 조사 중은 하늘, 실패는 옅은 빨강 계열. */
export function Band({ tone, title, children, live }: { tone: "success" | "info" | "error"; title: string; children?: ReactNode; live?: boolean }) {
  return (
    <div className={`cs-band ${tone}`} role={tone === "error" ? "alert" : "status"}>
      {live && <span className="live" aria-hidden="true" />}
      <div><b>{title}</b>{children && <> {children}</>}</div>
    </div>
  );
}

/** 접고 펴는 칸. 제목 옆 숫자는 안에 든 것의 수다. */
export function Expand({ title, count, open, children }: { title: ReactNode; count?: number; open?: boolean; children: ReactNode }) {
  return (
    <details className="cs-expand" open={open}>
      <summary><span className="cs-expand-title">{title}</span>{count != null && <Count n={count} />}</summary>
      <div className="cs-expand-body">{children}</div>
    </details>
  );
}

/** 탭 안의 큰 제목(`근거 원인 (1)`, `1단계: 바로 실행`). */
export const Heading = ({ children, count, hint }: { children: ReactNode; count?: number; hint?: ReactNode }) => (
  <div className="cs-heading"><h2>{children}{count != null && <Count n={count} />}</h2>{hint && <p>{hint}</p>}</div>
);
