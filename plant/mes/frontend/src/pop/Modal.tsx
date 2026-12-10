import type { ReactNode } from "react";
import { BigButton } from "./BigButton";

interface Props {
  title: string;
  children: ReactNode;
  onClose?: () => void;
  /** 아래 버튼 줄(없으면 [닫기]만, onClose가 없으면 아무것도 없다) */
  footer?: ReactNode;
  wide?: boolean;
}

/** 터치용 창. 바깥을 눌러도 닫히지 않는다(실수로 닫아 입력을 잃지 않게). */
export function Modal({ title, children, onClose, footer, wide }: Props) {
  return (
    <div role="dialog" aria-modal="true" aria-label={title} className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
      <div className={`flex max-h-full w-full flex-col rounded-xl bg-white shadow-2xl ${wide ? "max-w-5xl" : "max-w-xl"}`}>
        <div className="border-b border-slate-300 px-5 py-3 text-2xl font-bold">{title}</div>
        <div className="min-h-0 flex-1 overflow-auto p-5 text-xl">{children}</div>
        {(footer || onClose) && (
          <div className="flex justify-end gap-3 border-t border-slate-300 px-5 py-3">
            {footer ?? <BigButton tone="neutral" onClick={onClose}>닫기</BigButton>}
          </div>
        )}
      </div>
    </div>
  );
}
