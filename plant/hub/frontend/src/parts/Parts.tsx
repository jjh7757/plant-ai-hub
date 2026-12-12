// 허브 화면들이 같이 쓰는 작은 부품.
import { ApiError } from "@plant/ui";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { badgeClass } from "../lib/status";

export const errText = (e: unknown) => (e instanceof ApiError ? e.message : e instanceof Error ? e.message : "처리하지 못했습니다.");

export function Card({ title, right, children, className }: { title: ReactNode; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`card ${className ?? ""}`}>
      <div className="card-head"><span>{title}</span>{right && <span className="flex items-center gap-1.5 font-normal">{right}</span>}</div>
      <div className="card-body">{children}</div>
    </section>
  );
}

export const Badge = ({ name, children }: { name: string | null | undefined; children?: ReactNode }) =>
  name ? <span className={badgeClass(name)}>{children ?? name}</span> : null;

export function PageTitle({ id, title, children }: { id?: string; title: string; children?: ReactNode }) {
  return (
    <div className="mb-2 flex flex-wrap items-center gap-2">
      <h1 className="text-[15px] font-semibold">{title}</h1>
      {id && <span className="text-[12px] text-ink-2">{id}</span>}
      <div className="flex-1" />
      {children}
    </div>
  );
}

export function Kv({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="kv">
      {rows.map(([k, v]) => <div key={k} className="contents"><dt>{k}</dt><dd className="m-0 break-all">{v ?? ""}</dd></div>)}
    </dl>
  );
}

export const Empty = ({ children }: { children: ReactNode }) => <div className="p-3 text-center text-ink-2">{children}</div>;

export const ErrorLine = ({ text }: { text: string }) => (text ? <div className="mb-2 text-danger" role="alert">{text}</div> : null);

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
