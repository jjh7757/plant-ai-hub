// 코드도움 창과 코드도움 호출.
import { useEffect, useRef, useState } from "react";
import { ApiError, get, qs } from "../api/client";
import type { CodeHelpResponse, Json } from "../api/types";
import { Modal } from "../shell/Dialogs";

export function searchCodeHelp(kind: string, q: string, programId: string, ctx: Json): Promise<CodeHelpResponse> {
  const ctxParam = Object.keys(ctx).length ? JSON.stringify(ctx) : undefined;
  return get<CodeHelpResponse>(`sy/codehelp/${encodeURIComponent(kind)}${qs({ q, program_id: programId, ctx: ctxParam })}`);
}

export function CodeHelpDialog({ title, kind, programId, ctx, initialQ, initial, onPick, onClose }: {
  title: string; kind: string; programId: string; ctx: Json; initialQ: string;
  initial?: CodeHelpResponse; onPick: (row: Json) => void; onClose: () => void;
}) {
  const [q, setQ] = useState(initialQ);
  const [res, setRes] = useState<CodeHelpResponse | null>(initial ?? null);
  const [err, setErr] = useState("");
  const [idx, setIdx] = useState(0);
  const listRef = useRef<HTMLDivElement>(null);

  async function run(text: string) {
    setErr("");
    try { setRes(await searchCodeHelp(kind, text, programId, ctx)); setIdx(0); }
    catch (e) { setErr(e instanceof ApiError ? e.message : "검색하지 못했습니다."); }
  }
  useEffect(() => { if (!initial) void run(initialQ); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);

  const rows = res?.rows ?? [];
  const pick = (r: Json | undefined) => { if (r) onPick(r); };

  function onKey(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown") { e.preventDefault(); setIdx((i) => Math.min(rows.length - 1, i + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setIdx((i) => Math.max(0, i - 1)); }
    else if (e.key === "Enter") {
      e.preventDefault();
      // 검색어를 바꾸고 Enter면 다시 찾고, 그대로면 고른 줄을 쓴다.
      if (e.target instanceof HTMLInputElement && q !== (res ? lastQ.current : q)) { lastQ.current = q; void run(q); }
      else pick(rows[idx]);
    }
  }
  const lastQ = useRef(initialQ);
  useEffect(() => { listRef.current?.querySelector<HTMLElement>(`[data-i="${idx}"]`)?.scrollIntoView({ block: "nearest" }); }, [idx]);

  return (
    <Modal title={title} onClose={onClose} width={640}
      footer={<><button className="btn" onClick={onClose}>취소</button><button className="btn btn-primary" disabled={!rows[idx]} onClick={() => pick(rows[idx])}>선택</button></>}>
      <div onKeyDown={onKey}>
        <div className="mb-2 flex gap-1.5">
          <input className="inp" autoFocus value={q} placeholder="코드 또는 이름" onChange={(e) => setQ(e.target.value)} aria-label="검색어" />
          <button className="btn" onClick={() => { lastQ.current = q; void run(q); }}>검색</button>
        </div>
        {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
        <div ref={listRef} className="sheet-scroll" style={{ height: 260 }}>
          <table className="w-full border-collapse">
            <thead className="sticky top-0 bg-head">
              <tr>{res?.columns.map((c) => <th key={c.name} className="h-[26px] border-b border-line px-2 text-left font-semibold">{c.label}</th>)}</tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i} data-i={i} className={i === idx ? "bg-accent-soft" : "hover:bg-[#f7f8f9]"} style={{ cursor: "default" }}
                  onClick={() => setIdx(i)} onDoubleClick={() => pick(r)}>
                  {res?.columns.map((c) => <td key={c.name} className="h-[26px] border-b border-line-soft px-2">{r[c.name] == null ? "" : String(r[c.name])}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
          {res && rows.length === 0 && <div className="p-4 text-center text-ink-2">검색 결과가 없습니다.</div>}
        </div>
      </div>
    </Modal>
  );
}
