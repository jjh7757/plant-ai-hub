// 알림(토스트)과 확인 창. 브라우저 기본 alert/confirm 대신 쓴다.
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

type Kind = "info" | "error";
interface Toast { id: number; kind: Kind; text: string }

interface DialogsValue {
  notify: (text: string, kind?: Kind) => void;
  confirm: (text: string, opts?: { ok?: string; danger?: boolean }) => Promise<boolean>;
}

const Ctx = createContext<DialogsValue | null>(null);

export function Modal({ title, onClose, children, footer, width }: {
  title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; width?: number;
}) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } };
    window.addEventListener("keydown", h, true);
    return () => window.removeEventListener("keydown", h, true);
  }, [onClose]);
  return (
    <div className="dlg-back" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="dlg" role="dialog" aria-label={title} style={width ? { width } : undefined}>
        <div className="dlg-title"><span>{title}</span><button className="btn" onClick={onClose} aria-label="닫기">닫기</button></div>
        <div className="dlg-body">{children}</div>
        {footer && <div className="dlg-foot">{footer}</div>}
      </div>
    </div>
  );
}

export function DialogsProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [ask, setAsk] = useState<{ text: string; ok: string; danger: boolean; resolve: (v: boolean) => void } | null>(null);
  const idRef = useRef(0);

  const notify = useCallback((text: string, kind: Kind = "info") => {
    const id = ++idRef.current;
    setToasts((t) => [...t, { id, kind, text }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), kind === "error" ? 7000 : 3500);
  }, []);

  const confirm = useCallback((text: string, opts?: { ok?: string; danger?: boolean }) =>
    new Promise<boolean>((resolve) => setAsk({ text, ok: opts?.ok ?? "확인", danger: !!opts?.danger, resolve })), []);

  const value = useMemo(() => ({ notify, confirm }), [notify, confirm]);
  const close = (v: boolean) => { ask?.resolve(v); setAsk(null); };

  return (
    <Ctx.Provider value={value}>
      {children}
      <div className="fixed right-3 top-10 z-[80] flex flex-col gap-1.5" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.kind === "error" ? "err" : ""}`} role={t.kind === "error" ? "alert" : "status"}>{t.text}</div>
        ))}
      </div>
      {ask && (
        <Modal title="확인" onClose={() => close(false)} width={360}
          footer={<>
            <button className="btn" onClick={() => close(false)}>취소</button>
            <button className={`btn ${ask.danger ? "btn-danger" : "btn-primary"}`} autoFocus onClick={() => close(true)}>{ask.ok}</button>
          </>}>
          <div style={{ whiteSpace: "pre-wrap" }}>{ask.text}</div>
        </Modal>
      )}
    </Ctx.Provider>
  );
}

export function useDialogs(): DialogsValue {
  const v = useContext(Ctx);
  if (!v) throw new Error("DialogsProvider 안에서만 쓸 수 있습니다.");
  return v;
}
