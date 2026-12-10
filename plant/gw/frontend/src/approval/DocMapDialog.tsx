// 03-07 문서연동맵. 관계도(상자와 선, SVG로 직접 그린다)와 목록 두 보기(03 5.7절).
// 볼 수 없는 문서는 잠금 상자로만 그리고, ERP 상자(회색)는 누를 수 없다.
import { get, Modal } from "@plant/ui";
import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router";
import { errMsg, fmtDate, fmtDateTime } from "../lib/format";
import { StatusBadge } from "../parts/StatusBadge";

interface MapNode {
  key: string; locked: boolean; level: number; label?: string; doc_id?: string; form_name?: string; title?: string; doc_no_label?: string;
  status?: string; badge?: string | null; submitted_at?: string | null; ended_at?: string | null; done_at?: string | null; is_self?: boolean;
  erp?: null | { doc_kind_name?: string | null; erp_doc_no?: string | null; appr_round?: number | null; result?: string | null; slip_no?: string | null;
    canceled?: { at?: string | null; by?: string | null } | null };
}
interface MapEdge { from: string; to: string; kind: string; label?: string | null }
interface MapItem { relation: string | null; level: number; locked: boolean; label?: string; form_name?: string; doc_id?: string; doc_no?: string | null; title?: string; status?: string; ended_at?: string | null }
interface MapResp { doc_id: string; depth: number; nodes: MapNode[]; edges: MapEdge[]; items: MapItem[] }

const W = 190, H = 74, GX = 90, GY = 28, ERP_W = 150, ERP_GAP = 24;

/** 선의 방향(참조한 쪽 → 참조된 쪽, 원본 → 사본, 회차 n → n+1)대로 열을 정한다. 되돌이 선이 있어도 반복을 끊는다. */
function layout(nodes: MapNode[], edges: MapEdge[]) {
  const rank = new Map<string, number>(nodes.map((n) => [n.key, 0]));
  for (let i = 0; i < nodes.length; i++) {
    let moved = false;
    for (const e of edges) {
      const a = rank.get(e.from), b = rank.get(e.to);
      if (a === undefined || b === undefined) continue;
      if (b < a + 1 && a + 1 <= nodes.length) { rank.set(e.to, a + 1); moved = true; }
    }
    if (!moved) break;
  }
  const min = Math.min(...rank.values());
  const cols = new Map<number, MapNode[]>();
  for (const n of nodes) {
    const r = (rank.get(n.key) ?? 0) - min;
    cols.set(r, [...(cols.get(r) ?? []), n]);
  }
  const hasErp = nodes.some((n) => n.erp);
  const pos = new Map<string, { x: number; y: number }>();
  let maxRows = 0;
  for (const [r, list] of cols) { maxRows = Math.max(maxRows, list.length); list.forEach((n, i) => pos.set(n.key, { x: 10 + r * (W + GX + (hasErp ? ERP_W + ERP_GAP : 0)), y: 10 + i * (H + GY) })); }
  const colN = Math.max(...cols.keys()) + 1;
  return { pos, width: 20 + colN * (W + GX + (hasErp ? ERP_W + ERP_GAP : 0)) - GX, height: 20 + maxRows * (H + GY) - GY };
}

const clip = (s: string | undefined, n: number) => ((s ?? "").length > n ? `${(s ?? "").slice(0, n)}…` : s ?? "");

function Graph({ data, selected, onSelect }: { data: MapResp; selected: string | null; onSelect: (k: string) => void }) {
  const { pos, width, height } = useMemo(() => layout(data.nodes, data.edges), [data]);
  return (
    <div className="overflow-auto border border-line bg-panel">
      <svg width={width} height={height} role="img" aria-label="문서 관계도" style={{ minWidth: width }}>
        <defs>
          <marker id="map-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M0,0 L10,5 L0,10 z" fill="#5b6168" />
          </marker>
        </defs>
        {data.edges.map((e, i) => {
          const a = pos.get(e.from), b = pos.get(e.to);
          if (!a || !b) return null;
          const hasErpA = data.nodes.find((n) => n.key === e.from)?.erp;
          const x1 = a.x + W + (hasErpA ? ERP_W + ERP_GAP : 0), y1 = a.y + H / 2, x2 = b.x, y2 = b.y + H / 2;
          const mx = (x1 + x2) / 2;
          return (
            <g key={i}>
              <path d={`M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`} fill="none" stroke="#5b6168" markerEnd="url(#map-arrow)"
                strokeWidth={e.kind === "ERP 회차" ? 3 : 1.5} strokeDasharray={e.kind === "복사원본" ? "5 4" : undefined} />
              <text x={mx} y={(y1 + y2) / 2 - 4} textAnchor="middle" fontSize="11" fill="#5b6168" stroke="#fff" strokeWidth="3" paintOrder="stroke">
                {e.label ?? e.kind}
              </text>
            </g>
          );
        })}
        {data.nodes.map((n) => {
          const p = pos.get(n.key);
          if (!p) return null;
          if (n.locked) {
            return (
              <g key={n.key} transform={`translate(${p.x},${p.y})`}>
                <rect width={W} height={H} fill="#eef0f2" stroke="#8d939a" strokeDasharray="4 3" />
                <text x={W / 2} y={H / 2 - 4} textAnchor="middle" fontSize="18">🔒</text>
                <text x={W / 2} y={H / 2 + 16} textAnchor="middle" fontSize="12" fill="#5b6168">{n.label ?? "열람 권한 없는 문서"}</text>
              </g>
            );
          }
          const on = selected === n.key;
          return (
            <g key={n.key}>
              <g transform={`translate(${p.x},${p.y})`} tabIndex={0} role="button" aria-label={`${n.form_name} ${n.doc_id} ${n.title}`} style={{ cursor: "pointer", outline: "none" }}
                onClick={() => onSelect(n.key)} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") onSelect(n.key); }}>
                <rect width={W} height={H} fill={n.is_self ? "#e6eef6" : "#fff"} stroke={on ? "#2c5f8e" : "#8d939a"} strokeWidth={on || n.is_self ? 2 : 1} />
                <text x={8} y={16} fontSize="11" fill="#2c5f8e" fontWeight="600">{clip(n.form_name, 18)}</text>
                <text x={8} y={32} fontSize="11" fill="#5b6168">{n.doc_id}</text>
                <text x={8} y={48} fontSize="12" fontWeight="600">{clip(n.title, 17)}</text>
                <text x={8} y={65} fontSize="11" fill="#5b6168">{n.doc_no_label} · {n.badge ?? n.status}</text>
              </g>
              {n.erp && (
                <g transform={`translate(${p.x + W + ERP_GAP},${p.y})`} aria-label="ERP 상자">
                  <line x1={-ERP_GAP} y1={H / 2} x2={0} y2={H / 2} stroke="#8d939a" />
                  <rect width={ERP_W} height={H} fill="#eef0f2" stroke="#b8bdc3" />
                  <text x={8} y={16} fontSize="11" fill="#5b6168" fontWeight="600">ERP</text>
                  <text x={8} y={32} fontSize="11" fill="#5b6168">{clip(n.erp.doc_kind_name ?? "", 14)}</text>
                  <text x={8} y={47} fontSize="11" fill="#5b6168">{clip(n.erp.erp_doc_no ?? "", 16)}{n.erp.appr_round ? ` · ${n.erp.appr_round}회차` : ""}</text>
                  <text x={8} y={63} fontSize="11" fill={n.erp.canceled ? "#b3261e" : "#5b6168"}>
                    {n.erp.canceled ? "확정취소" : clip([n.erp.result, n.erp.slip_no].filter(Boolean).join(" "), 18)}
                  </text>
                </g>
              )}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

export function DocMapDialog({ docId, onClose }: { docId: string; onClose: () => void }) {
  const navigate = useNavigate();
  const [data, setData] = useState<MapResp | null>(null);
  const [err, setErr] = useState("");
  const [view, setView] = useState<"관계도" | "목록">("관계도");
  const [sel, setSel] = useState<string | null>(null);

  useEffect(() => {
    get<MapResp>(`ap/docs/${encodeURIComponent(docId)}/map`).then(setData).catch((e) => setErr(errMsg(e)));
  }, [docId]);

  const self = data?.nodes.find((n) => n.is_self);
  const card = data?.nodes.find((n) => n.key === sel && !n.locked);
  const open = (id: string) => { onClose(); navigate(`/approval/docs/${encodeURIComponent(id)}?from=map`); };

  return (
    <Modal title="문서연동맵" onClose={onClose} width={860} footer={<button className="btn" onClick={onClose}>닫기</button>}>
      {err && <div className="text-danger" role="alert">{err}</div>}
      {!data && !err && <div className="text-ink-2">불러오는 중입니다.</div>}
      {data && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex flex-1 items-center gap-2"><span className="lbl">문서명</span><input className="inp" readOnly value={self?.title ?? ""} /></label>
            <label className="flex items-center gap-1"><span className="sr-only">보기</span>
              <select className="inp w-auto" value={view} onChange={(e) => setView(e.target.value as "관계도" | "목록")}><option>관계도</option><option>목록</option></select>
            </label>
          </div>
          {view === "관계도" ? (
            <>
              {data.nodes.length === 1 && <div className="text-ink-2">이어진 문서가 없습니다.</div>}
              <Graph data={data} selected={sel} onSelect={setSel} />
              {card && (
                <div className="border border-line bg-panel px-3 py-2" role="region" aria-label="문서 요약">
                  <div className="flex flex-wrap items-center gap-2">
                    <b>{card.title}</b><StatusBadge status={card.badge ?? card.status ?? ""} />
                  </div>
                  <div className="text-[12px] text-ink-2">문서번호 {card.doc_no_label} · 기안일 {fmtDate(card.submitted_at)} · 결재 상태 {card.status}{card.ended_at ? ` · 완료 ${fmtDateTime(card.ended_at)}` : ""}</div>
                  {!card.is_self && card.doc_id && <button className="btn mt-1" onClick={() => open(card.doc_id!)}>문서 열기</button>}
                </div>
              )}
            </>
          ) : (
            <div className="overflow-x-auto border border-line">
              <table className="w-full border-collapse text-left">
                <thead><tr className="bg-head">{["관계", "단계", "양식", "결재 문서 ID", "문서번호", "제목", "상태", "완료일"].map((h) => <th key={h} className="whitespace-nowrap border-b border-line px-2 py-1 font-semibold">{h}</th>)}</tr></thead>
                <tbody>
                  {data.items.length === 0 && <tr><td colSpan={8} className="px-2 py-4 text-center text-ink-2">이어진 문서가 없습니다.</td></tr>}
                  {data.items.map((it, i) => it.locked ? (
                    <tr key={i} className="border-b border-line-soft text-ink-2"><td className="px-2 py-1">{it.relation}</td><td className="px-2 py-1">{it.level}</td><td colSpan={6} className="px-2 py-1">🔒 {it.label ?? "열람 권한 없는 문서"}</td></tr>
                  ) : (
                    <tr key={i} className="cursor-pointer border-b border-line-soft hover:bg-[#f7f8f9]" onClick={() => it.doc_id && open(it.doc_id)}>
                      <td className="px-2 py-1">{it.relation}</td><td className="px-2 py-1">{it.level}</td><td className="px-2 py-1">{it.form_name}</td>
                      <td className="px-2 py-1">{it.doc_id}</td><td className="px-2 py-1">{it.doc_no ?? "미부여"}</td><td className="px-2 py-1">{it.title}</td>
                      <td className="px-2 py-1">{it.status}</td><td className="px-2 py-1">{fmtDate(it.ended_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}
