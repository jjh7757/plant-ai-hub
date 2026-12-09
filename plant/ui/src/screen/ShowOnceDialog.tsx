// 한 번만 보여 주는 값(액션 응답의 show). 창을 닫으면 값은 어디에도 남지 않는다(부모가 상태를 지운다).
import { useState } from "react";
import type { ShowValue } from "../api/types";
import { Modal } from "../shell/Dialogs";

export function ShowOnceDialog({ values, onClose }: { values: ShowValue[]; onClose: () => void }) {
  const [copied, setCopied] = useState<string | null>(null);
  async function copy(v: ShowValue) {
    try { await navigator.clipboard.writeText(v.value); }
    catch {
      // 클립보드 권한이 없을 때: 임시 입력 칸으로 복사
      const t = document.createElement("textarea"); t.value = v.value; document.body.appendChild(t); t.select(); document.execCommand("copy"); t.remove();
    }
    setCopied(v.label);
  }
  return (
    <Modal title="한 번만 보여 드립니다" onClose={onClose} width={480} footer={<button className="btn btn-primary" onClick={onClose}>닫기</button>}>
      <p className="mb-2 text-danger">이 창을 닫으면 다시 볼 수 없습니다. 지금 복사해 안전한 곳에 두세요.</p>
      <div className="flex flex-col gap-2">
        {values.map((v) => (
          <div key={v.label} className="grid grid-cols-[90px_1fr_auto] items-center gap-1.5">
            <span className="lbl">{v.label}</span>
            <input className="inp" readOnly value={v.value} aria-label={v.label} onFocus={(e) => e.target.select()} style={{ fontFamily: "monospace" }} />
            {v.copy && <button className="btn" onClick={() => void copy(v)}>{copied === v.label ? "복사됨" : "복사"}</button>}
          </div>
        ))}
      </div>
    </Modal>
  );
}
