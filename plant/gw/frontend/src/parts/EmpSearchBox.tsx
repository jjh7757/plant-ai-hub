// 사원 검색 칸: 두 글자 이상 넣으면 찾아서 목록으로 보이고, 고르면 onPick을 부른다(01 7.7절 `이름, 부서, 이메일 검색`).
// 기본은 조직도 검색(`org/search`)이다. 다른 찾기(예: 대결자 후보)는 `fetcher`로 바꾼다.
import { get } from "@plant/ui";
import { useEffect, useRef, useState } from "react";
import { errMsg, qs } from "../lib/format";
import { Badge } from "./Badge";

export interface EmpHit {
  emp_no: string;
  /** `이름 직급` */
  label: string;
  dept_name?: string | null;
  badges?: string[];
  email?: string | null;
}

export const SEARCH_PLACEHOLDER = "이름, 부서, 이메일 검색";

const orgSearch = async (q: string): Promise<EmpHit[]> => {
  const r = await get<{ rows: EmpHit[] }>(`org/search${qs({ q, limit: 20 })}`);
  return r.rows;
};

export function EmpSearchBox({ onPick, fetcher = orgSearch, minChars = 2, placeholder = SEARCH_PLACEHOLDER, disabled }: {
  onPick: (emp: EmpHit) => void;
  fetcher?: (q: string) => Promise<EmpHit[]>;
  minChars?: number;
  placeholder?: string;
  disabled?: boolean;
}) {
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<EmpHit[]>([]);
  const [err, setErr] = useState("");
  const [open, setOpen] = useState(false);
  const seq = useRef(0);

  useEffect(() => {
    const text = q.trim();
    if (text.length < minChars) { setRows([]); setErr(""); return; }
    const mine = ++seq.current;
    const t = setTimeout(() => {
      fetcher(text).then((r) => { if (mine === seq.current) { setRows(r); setErr(""); } })
        .catch((e) => { if (mine === seq.current) { setRows([]); setErr(errMsg(e)); } });
    }, 250);
    return () => clearTimeout(t);
  }, [q, fetcher, minChars]);

  return (
    <div className="relative">
      <input className="inp" value={q} disabled={disabled} placeholder={placeholder} aria-label={placeholder} onFocus={() => setOpen(true)}
        onChange={(e) => { setQ(e.target.value); setOpen(true); }} onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }} />
      {open && q.trim().length >= minChars && (
        <div className="absolute left-0 right-0 top-full z-30 max-h-64 overflow-auto border border-line bg-panel shadow-md" role="listbox">
          {err && <div className="p-2 text-danger">{err}</div>}
          {!err && rows.length === 0 && <div className="p-2 text-ink-2">찾은 사람이 없습니다.</div>}
          {rows.map((r) => (
            <button key={r.emp_no} role="option" aria-selected={false} className="flex w-full items-center justify-between gap-2 px-2 py-1 text-left hover:bg-head"
              onClick={() => { onPick(r); setOpen(false); setQ(""); }}>
              <span className="min-w-0 truncate">{r.label}{r.dept_name ? <span className="text-ink-2"> · {r.dept_name}</span> : null}</span>
              <span className="flex shrink-0 gap-1">{r.badges?.map((b) => <Badge key={b}>{b}</Badge>)}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
