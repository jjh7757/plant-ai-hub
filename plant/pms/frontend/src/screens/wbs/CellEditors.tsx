// 표 칸 안에서 쓰는 입력: 글·숫자·날짜 한 줄 입력과 목록 선택. Enter·포커스 이탈은 확정, Esc는 취소.
import { useRef, useState } from "react";

export interface Opt { value: string; label: string }

export function TextEditor({ value, kind, onCommit, onCancel }: { value: string; kind: "text" | "int" | "date"; onCommit: (v: string) => void; onCancel: () => void }) {
  const [v, setV] = useState(value);
  const done = useRef(false);
  const finish = (ok: boolean) => { if (done.current) return; done.current = true; if (ok) onCommit(v); else onCancel(); };
  return (
    <input className="inp" autoFocus style={{ height: 22 }} type={kind === "date" ? "date" : kind === "int" ? "number" : "text"} value={v} aria-label="칸 편집"
      onChange={(e) => setV(e.target.value)} onFocus={(e) => e.target.select?.()} onClick={(e) => e.stopPropagation()}
      onBlur={() => finish(true)}
      onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); finish(true); } else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); finish(false); } }} />
  );
}

export function SelectEditor({ value, opts, blank, onCommit, onCancel }: { value: string; opts: Opt[]; blank?: boolean; onCommit: (v: string) => void; onCancel: () => void }) {
  const done = useRef(false);
  const finish = (v: string | null) => { if (done.current) return; done.current = true; if (v === null) onCancel(); else onCommit(v); };
  return (
    <select className="inp" autoFocus style={{ height: 22 }} defaultValue={value} aria-label="칸 선택" onClick={(e) => e.stopPropagation()}
      onChange={(e) => finish(e.target.value)} onBlur={() => finish(null)} onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); finish(null); } }}>
      {(blank || !value) && <option value="">{blank ? "(없음)" : ""}</option>}
      {opts.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
    </select>
  );
}
