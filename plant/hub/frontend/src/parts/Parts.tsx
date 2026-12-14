// 허브 화면들이 같이 쓰는 작은 부품.
import { ApiError } from "@plant/ui";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { dotColor, label } from "../lib/status";

export const errText = (e: unknown) => (e instanceof ApiError ? e.message : e instanceof Error ? e.message : "처리하지 못했습니다.");

/** 화면 안의 한 구역. 상자를 두르지 않고 제목과 간격으로만 나눈다. */
export function Block({ title, right, children, className }: { title?: ReactNode; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`blk min-w-0 ${className ?? ""}`}>
      {(title || right) && <div className="blk-head"><h2>{title}</h2>{right && <div className="flex flex-wrap items-center gap-2">{right}</div>}</div>}
      {children}
    </section>
  );
}

/** 상태 이름: 색 점 + 글. 색만으로 뜻을 전하지 않는다. */
export const Badge = ({ name, children }: { name: string | null | undefined; children?: ReactNode }) =>
  name ? <span className="st"><i className="gf-dot" style={{ background: dotColor(name) }} />{children ?? label(name)}</span> : null;

export function PageTitle({ title, state, children }: { title: ReactNode; state?: ReactNode; children?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-center gap-2">
      <h1 className="m-0 mr-2 text-[24px] leading-[32px] font-normal">{title}</h1>
      {state}
      <div className="flex-1" />
      {children}
    </div>
  );
}

/** 제목 아래 한 줄 정보(이름 위, 값 아래). 빈 값은 뺀다. */
export function Info({ rows }: { rows: [string, ReactNode][] }) {
  return <dl className="info">{rows.filter(([, v]) => v != null && v !== "").map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>;
}

export function Kv({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="kv">
      {rows.filter(([, v]) => v != null && v !== "").map(([k, v]) => <div key={k} className="contents"><dt>{k}</dt><dd className="m-0 break-words">{v}</dd></div>)}
    </dl>
  );
}

export function Tabs<K extends string>({ items, on, onPick }: { items: readonly { key: K; label: ReactNode }[]; on: K; onPick: (k: K) => void }) {
  return (
    <div className="tab-strip" role="tablist">
      {items.map((t) => <button key={t.key} role="tab" aria-selected={on === t.key} className={`tab ${on === t.key ? "on" : ""}`} onClick={() => onPick(t.key)}>{t.label}</button>)}
    </div>
  );
}

export const Refresh = ({ onClick }: { onClick: () => void }) => (
  <button className="btn" onClick={onClick} aria-label="새로 고침" title="새로 고침">
    <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9M13.5 1.5v3h-3" fill="none" stroke="currentColor" strokeWidth="1.5" /></svg>
  </button>
);

export const Empty = ({ children }: { children: ReactNode }) => <div className="py-3 text-ink-2">{children}</div>;

export const ErrorLine = ({ text }: { text: string }) => (text ? <div className="mb-3 text-danger" role="alert">{text}</div> : null);

/** GET 하나를 불러 들고 있는다. `reload`로 다시 부른다. */
export function useLoad<T>(fn: () => Promise<T>, deps: unknown[]): { data: T | null; error: string; loading: boolean; reload: () => Promise<void> } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const run = useCallback(fn, deps);
  const reload = useCallback(async () => {
    setLoading(true);
    try { setData(await run()); setError(""); } catch (e) { setError(errText(e)); } finally { setLoading(false); }
  }, [run]);
  useEffect(() => { void reload(); }, [reload]);
  return { data, error, loading, reload };
}
